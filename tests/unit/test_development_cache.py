# SPDX-License-Identifier: Apache-2.0
"""The last published development image is found as build cache, or the build goes without (#203)."""
from datetime import datetime, timezone
import http.server
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import urllib.error

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('development_cache', ROOT / 'tools/development_cache.py')
CACHE = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = CACHE
spec.loader.exec_module(CACHE)

BASE = f'https://{CACHE.REGISTRY}/v2/{CACHE.REPOSITORY}'


class Registry:
    """An in-memory registry: tags, which of them carry inline cache metadata, and outages."""

    def __init__(self, with_cache=(), without_cache=(), other_tags=(), page_size=1000, broken=()):
        self.with_cache = set(with_cache)
        self.tags = [*with_cache, *without_cache, *other_tags]
        self.page_size = page_size
        self.broken = set(broken)
        self.requests = []

    def __call__(self, url, accept='application/json'):
        self.requests.append(url)
        if url.startswith(f'{BASE}/tags/list'):
            return self._tags(url)
        if url.startswith(f'{BASE}/manifests/'):
            tag = url.rsplit('/', 1)[1]
            if tag in self.broken:
                raise urllib.error.URLError('registry unavailable')
            return json.dumps({'config': {'digest': f'sha256:{tag}'}}).encode(), {}
        if url.startswith(f'{BASE}/blobs/sha256:'):
            tag = url.rsplit(':', 1)[1]
            config = {'architecture': 'amd64'}
            if tag in self.with_cache:
                config[CACHE.INLINE_CACHE_KEY] = [{'digest': 'sha256:layer'}]
            return json.dumps(config).encode(), {}
        raise AssertionError(url)

    def _tags(self, url):
        start = int(url.split('last=', 1)[1]) if 'last=' in url else 0
        page = self.tags[start:start + self.page_size]
        headers = {}
        if start + self.page_size < len(self.tags):
            headers['Link'] = f'<{BASE}/tags/list?n=1000&last={start + self.page_size}>; rel="next"'
        return json.dumps({'tags': page}).encode(), headers


def test_the_newest_earlier_image_with_inline_cache_is_chosen():
    registry = Registry(with_cache=['2.8.0-development-amd64', '2.7.9-development-amd64'])
    assert CACHE.resolve('amd64', get=registry) == f'{CACHE.REGISTRY}/{CACHE.REPOSITORY}:2.8.0-development-amd64'


def test_versions_compare_numerically_not_alphabetically():
    registry = Registry(with_cache=['2.9.0-development-amd64', '2.10.0-development-amd64'])
    assert CACHE.resolve('amd64', get=registry).endswith(':2.10.0-development-amd64')


def test_images_without_inline_cache_are_skipped_for_an_older_one_that_has_it():
    registry = Registry(with_cache=['2.6.0-development-amd64'],
                        without_cache=['2.7.1-development-amd64', '2.7.2-development-amd64'])
    assert CACHE.resolve('amd64', get=registry).endswith(':2.6.0-development-amd64')


def test_no_previous_image_with_cache_metadata_means_no_cache_source():
    """The 2.7.x images carry no inline cache: the build proceeds without one."""
    registry = Registry(without_cache=['2.7.0-development-amd64', '2.7.1-development-amd64'])
    assert CACHE.resolve('amd64', get=registry) is None


def test_an_empty_registry_means_no_cache_source():
    assert CACHE.resolve('amd64', get=Registry()) is None


def test_only_the_requested_architecture_and_development_tags_count():
    registry = Registry(with_cache=['2.8.0-development-arm64', '2.8.0', '2.8.0-development',
                                    '2.8.0-amd64', '2.7.0-development-amd64'])
    assert CACHE.resolve('amd64', get=registry).endswith(':2.7.0-development-amd64')
    assert CACHE.resolve('arm64', get=registry).endswith(':2.8.0-development-arm64')


def test_the_version_being_built_is_never_its_own_cache():
    registry = Registry(with_cache=['2.8.0-development-amd64', '2.7.9-development-amd64'])
    assert CACHE.resolve('amd64', '2.8.0', get=registry).endswith(':2.7.9-development-amd64')


def test_a_long_tag_list_is_followed_across_pages():
    tags = [f'1.0.{n}-development-amd64' for n in range(5)]
    registry = Registry(with_cache=['2.0.0-development-amd64'], without_cache=tags, page_size=2)
    registry.tags = [*tags, '2.0.0-development-amd64']  # The newest tag is on the last page.
    assert CACHE.resolve('amd64', get=registry).endswith(':2.0.0-development-amd64')
    assert sum('tags/list' in url for url in registry.requests) == 3


def test_a_registry_outage_does_not_raise_and_means_no_cache_source():
    def down(url, accept='application/json'):
        raise urllib.error.URLError('connection refused')

    assert CACHE.resolve('amd64', get=down) is None

    def garbage(url, accept='application/json'):
        return b'<html>bad gateway</html>', {}

    assert CACHE.resolve('amd64', get=garbage) is None


def test_one_unreadable_image_falls_back_to_the_next_candidate():
    registry = Registry(with_cache=['2.8.0-development-amd64', '2.7.9-development-amd64'],
                        broken=['2.8.0-development-amd64'])
    assert CACHE.resolve('amd64', get=registry).endswith(':2.7.9-development-amd64')


def test_the_command_exits_zero_and_exports_nothing_when_the_registry_is_unreachable(tmp_path):
    """A release must never fail because no earlier image can serve as cache."""
    env_file = tmp_path / 'env'
    result = subprocess.run(
        [sys.executable, str(ROOT / 'tools/development_cache.py'), 'amd64', '2.8.0'],
        env={**os.environ, 'GITHUB_ENV': str(env_file), 'HTTPS_PROXY': 'http://127.0.0.1:9',
             'https_proxy': 'http://127.0.0.1:9'},
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert not env_file.exists()
    assert 'building without a cache source' in result.stdout


def test_main_returns_the_reference_the_build_step_exports(tmp_path, monkeypatch):
    reference = f'{CACHE.REGISTRY}/{CACHE.REPOSITORY}:2.8.0-development-amd64'
    monkeypatch.setattr(CACHE, 'resolve', lambda arch, current='': reference)
    assert CACHE.main(['amd64', '2.9.0']) == reference


def _wrapper(tmp_path, **settings):
    env = {k: v for k, v in os.environ.items()
           if k not in ('COMPOSE_FILE', 'LIVINGPROOF_DEVELOPMENT_CACHE_FROM')}
    env.update(settings)
    result = subprocess.run(
        ['sh', str(ROOT / 'docker/with-build-cache.sh'), 'sh', '-c', 'printf %s "${COMPOSE_FILE:-unset}"'],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    return result.stdout


def test_a_build_without_a_cache_source_keeps_its_compose_files(tmp_path):
    assert _wrapper(tmp_path) == 'unset'
    assert _wrapper(tmp_path, LIVINGPROOF_DEVELOPMENT_CACHE_FROM='') == 'unset'
    assert _wrapper(tmp_path, COMPOSE_FILE='compose.yml:host.yml') == 'compose.yml:host.yml'


def test_a_cache_source_adds_the_cache_override_after_any_other_compose_file(tmp_path):
    reference = 'ghcr.io/living-proof-labs/livingproof:2.8.0-development-amd64'
    assert _wrapper(tmp_path, LIVINGPROOF_DEVELOPMENT_CACHE_FROM=reference) == \
        'compose.yml:docker/compose.cache.yml'
    assert _wrapper(tmp_path, LIVINGPROOF_DEVELOPMENT_CACHE_FROM=reference,
                    COMPOSE_FILE='compose.yml:docker/compose.build-ca.yml') == \
        'compose.yml:docker/compose.build-ca.yml:docker/compose.cache.yml'
    assert (ROOT / 'docker/compose.cache.yml').is_file()


class Runaway(BaseException):
    """Escapes the resolver's catch-all, so a request loop fails the test instead of hanging."""


def test_a_truncated_registry_reply_means_no_cache_source():
    """A reply shorter than its Content-Length raises http.client.IncompleteRead (not OSError)."""
    class Truncated(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', '500')
            self.end_headers()
            self.wfile.write(b'{"tags"')
            self.close_connection = True

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(('127.0.0.1', 0), Truncated)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    local = f'http://127.0.0.1:{server.server_port}'
    try:
        get = lambda url, accept='application/json': CACHE.request(  # noqa: E731
            url.replace(f'https://{CACHE.REGISTRY}', local), accept)
        assert CACHE.resolve('amd64', get=get) is None
        registry = Registry(with_cache=['2.8.0-development-amd64'])
        def truncated_manifest(url, accept='application/json'):
            if '/manifests/' in url:
                return get(url, accept)
            return registry(url, accept)
        assert CACHE.resolve('amd64', get=truncated_manifest) is None
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('body', [b'[]', b'"tags"', b'1', b'null'])
def test_a_tag_list_that_is_not_a_json_object_means_no_cache_source(body):
    assert CACHE.resolve('amd64', get=lambda url, accept='application/json': (body, {})) is None


def test_an_image_config_that_is_a_string_naming_the_cache_key_is_not_cache_metadata():
    registry = Registry(with_cache=['2.8.0-development-amd64'])
    def config(url, accept='application/json'):
        return (b'"moby.buildkit.cache.v0"', {}) if '/blobs/' in url else registry(url, accept)
    assert CACHE.resolve('amd64', get=config) is None


def _looping_registry(next_url):
    requests = []

    def get(url, accept='application/json'):
        requests.append(url)
        if len(requests) > 100:
            raise Runaway(f'{len(requests)} tag list requests')
        tags = ['2.8.0-development-amd64'] if len(requests) == 1 else []
        return json.dumps({'tags': tags}).encode(), {'Link': f'<{next_url(url, len(requests))}>; rel="next"'}
    return get, requests


def test_a_tag_list_linking_to_itself_ends_with_no_cache_source():
    get, requests = _looping_registry(lambda url, count: url)
    assert CACHE.resolve('amd64', get=get) is None
    assert len(requests) == 1


def test_an_endless_tag_list_stops_at_the_page_cap_with_no_cache_source():
    get, requests = _looping_registry(lambda url, count: f'{BASE}/tags/list?n=1000&last={count}')
    assert CACHE.resolve('amd64', get=get) is None
    assert len(requests) == CACHE.MAX_PAGES


def test_the_exported_cache_source_is_the_one_the_build_wrapper_uses(tmp_path):
    """The step's GITHUB_ENV line, fed to the next step, switches on the cache override."""
    reference = f'{CACHE.REGISTRY}/{CACHE.REPOSITORY}:2.8.0-development-amd64'
    env_file = tmp_path / 'env'
    CACHE.export('', str(env_file))
    assert not env_file.exists()
    CACHE.export(reference, str(env_file))
    exported = dict(line.split('=', 1) for line in env_file.read_text().splitlines())
    assert _wrapper(tmp_path, **exported) == 'compose.yml:docker/compose.cache.yml'


def _development_build_steps():
    workflow = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())
    return [step.get('run', '') for step in workflow['jobs']['build']['steps']]


def test_the_workflow_sets_the_utc_year_month_as_tools_epoch_before_the_development_build(tmp_path):
    """Structural (#203): the monthly refresh must reach `task dev:layer`, computed in UTC."""
    steps = _development_build_steps()
    epoch = [i for i, run in enumerate(steps) if 'LIVINGPROOF_TOOLS_EPOCH' in run]
    layer = [i for i, run in enumerate(steps) if run.strip() == 'task dev:layer']
    assert len(epoch) == 1 and len(layer) == 1 and epoch[0] < layer[0]
    env_file = tmp_path / 'env'
    before = datetime.now(timezone.utc).strftime('%Y-%m')
    subprocess.run(['bash', '-e', '-c', steps[epoch[0]]], check=True, timeout=30,
                   env={**os.environ, 'GITHUB_ENV': str(env_file), 'TZ': 'Pacific/Kiritimati'})
    after = datetime.now(timezone.utc).strftime('%Y-%m')
    exported = dict(line.split('=', 1) for line in env_file.read_text().splitlines())
    assert exported['LIVINGPROOF_TOOLS_EPOCH'] in (before, after)


def test_the_tools_epoch_reaches_every_apt_step_of_the_development_stage():
    """Structural (#203): compose passes the epoch and the Dockerfile declares it ahead of apt.

    The image test proves a new epoch rebuilds the apt layers; this keeps the wiring visible
    without Docker.
    """
    compose = yaml.safe_load((ROOT / 'compose.yml').read_text())
    assert compose['services']['development']['build']['args']['TOOLS_EPOCH'] == \
        '${LIVINGPROOF_TOOLS_EPOCH:-}'
    lines = (ROOT / 'Dockerfile').read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.endswith(' AS development'))
    end = next((i for i, line in enumerate(lines[start + 1:], start + 1) if line.startswith('FROM ')),
               len(lines))
    stage = lines[start:end]
    declared = stage.index('ARG TOOLS_EPOCH=')
    first_run = next(i for i, line in enumerate(stage) if line.startswith('RUN '))
    assert declared < first_run
