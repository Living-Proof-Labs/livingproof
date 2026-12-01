# SPDX-License-Identifier: Apache-2.0
"""One project source and generated lock own wheel and Debian release selection."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fetch_common', ROOT / 'tools/fetch_common.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_current_selection_matches_unconstrained_project_and_lock():
    chosen = module.selection()
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert 'livingproof-common' in project['project']['dependencies']
    assert 'livingproof-common' in project['build-system']['requires']
    assert project['tool']['uv']['sources']['livingproof-common']['url'] == chosen['base'] + chosen['wheel']
    assert 'uv build --no-sources' not in (ROOT / 'Taskfile.yml').read_text()


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    wheel, deb = b'original wheel', b'original deb'
    def checksum(content):
        return hashlib.sha256(content).hexdigest()
    version = '7.8.9'  # Different release proves no caller-specific version edits.
    base = f'https://github.com/{module.REPOSITORY}/releases/download/v{version}/'
    name = f'livingproof_common-{version}-py3-none-any.whl'
    debname = f'python3-livingproof-common_{version}_all.deb'
    url = base + name
    (tmp_path / 'pyproject.toml').write_text('[tool.uv.sources]\nlivingproof-common = {url = "'+url+'"}\n')
    (tmp_path / 'uv.lock').write_text('[[package]]\nname = "livingproof-common"\nversion = "'+version+'"\nsource = {url = "'+url+'"}\nwheels = [{url = "'+url+'", hash = "sha256:'+checksum(wheel)+'"}]\n')
    sums = f'{checksum(wheel)}  {name}\n{checksum(deb)}  {debname}\n'.encode()
    bodies = {name: wheel, debname: deb, 'SHA256SUMS': sums}
    release = {'tag_name': 'v'+version, 'immutable': True, 'draft': False, 'prerelease': False,
               'assets': [{'name': n, 'digest': 'sha256:'+checksum(b), 'browser_download_url': base+n}
                          for n, b in bodies.items()]}
    monkeypatch.setattr(module, 'read', lambda u: json.dumps(release).encode() if '/releases/tags/' in u else bodies[u.removeprefix(base)])
    return tmp_path, bodies, release, name, debname


def test_stages_exact_original_pair_from_lock(upstream):
    root, bodies, _, wheel, deb = upstream
    target = root / 'dist'
    module.fetch(target, root, artifacts=('wheel', 'deb'))
    assert {p.name: p.read_bytes() for p in target.iterdir()} == {n: bodies[n] for n in (wheel, deb)}


@pytest.mark.parametrize('damage', ['mutable', 'wrong_tag', 'wheel', 'deb', 'checksums', 'missing_deb', 'source_drift'])
def test_refuses_before_writing_any_assets(upstream, damage):
    root, bodies, release, wheel, deb = upstream
    if damage == 'mutable':
        release['immutable'] = False
    elif damage == 'wrong_tag':
        release['tag_name'] = 'v9.9.9'
    elif damage in ('wheel', 'deb', 'checksums'):
        bodies[{'wheel': wheel, 'deb': deb, 'checksums': 'SHA256SUMS'}[damage]] = b'tampered'
    elif damage == 'missing_deb':
        release['assets'] = [a for a in release['assets'] if a['name'] != deb]
    else:
        p = root / 'pyproject.toml'
        p.write_text(p.read_text().replace('7.8.9', '7.8.10'))
    with pytest.raises(ValueError):
        module.fetch(root / 'dist', root, artifacts=('wheel', 'deb'))
    assert not (root / 'dist').exists()


def test_metadata_reuses_scoped_release_request_without_authenticating_assets(monkeypatch):
    from io import BytesIO
    from livingproof import plugin_management
    api_calls, asset_calls = [], []
    monkeypatch.setenv('LIVINGPROOF_GITHUB_TOKEN', 'test-only-token')
    monkeypatch.setattr(plugin_management, 'request', lambda url: api_calls.append(url) or b'metadata')
    monkeypatch.setattr(module, 'urlopen', lambda url, **kw: asset_calls.append(url) or BytesIO(b'asset'))
    chosen = module.selection()
    api = f"https://api.github.com/repos/{module.REPOSITORY}/releases/tags/v{chosen['version']}"
    assert module.read(api) == b'metadata'
    asset = chosen['base'] + chosen['wheel']
    assert module.read(asset) == b'asset'
    assert api_calls == [api]
    assert asset_calls == [asset]  # plain URL, no Authorization-bearing Request


def test_packaging_token_is_step_local_and_forwarded_only_to_running_container():
    import yaml
    workflow = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())
    assert 'LIVINGPROOF_GITHUB_TOKEN' not in workflow.get('env', {})
    job = workflow['jobs']['build']
    assert 'LIVINGPROOF_GITHUB_TOKEN' not in job.get('env', {})
    steps = [s for s in job['steps'] if 'LIVINGPROOF_GITHUB_TOKEN' in s.get('env', {})]
    step, = steps
    assert step['env']['LIVINGPROOF_GITHUB_TOKEN'] == '${{ github.token }}'
    assert 'docker compose run' in step['run']
    assert '-e LIVINGPROOF_GITHUB_TOKEN development' in step['run']
    assert '--build-arg' not in step['run']


def test_read_only_packaging_and_separate_failure_reporting():
    import yaml
    jobs = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']
    build, report = jobs['build'], jobs['package-report']
    assert build['permissions'] == {'contents': 'read'}
    assert not any(s.get('uses') == './.github/actions/test-results' for s in build['steps'])
    gate, = [s for s in build['steps'] if '--publish-check false' in s.get('run', '')]
    assert gate['if'] == '${{ !cancelled() }}'
    upload, = [s for s in build['steps'] if s.get('with', {}).get('name', '').startswith('package-report-input-')]
    assert upload['if'] == '${{ !cancelled() }}'
    assert upload['with']['if-no-files-found'] == 'error'
    assert report['permissions'] == {'contents': 'read', 'checks': 'write'}
    assert report['needs'] == 'build'
    assert report['if'] == '${{ !cancelled() }}'  # reports survive build failure
    assert report['strategy']['matrix']['architecture'] == ['amd64', 'arm64']
    download = report['steps'][1]
    assert download['with']['name'] == upload['with']['name']
    assert download['continue-on-error'] is True  # missing input reaches strict JUnit gate
    publisher = report['steps'][2]
    assert publisher['uses'] == './.github/actions/test-results'
    assert publisher['if'] == '${{ !cancelled() }}'
    assert publisher['with']['path'] == upload['with']['path']
    assert jobs['consume']['needs'] == ['build', 'package-report']
    assert all('docker' not in s.get('run', '') and 'task setup' not in s.get('run', '')
               for s in report['steps'])


def test_normal_build_fetches_only_the_wheel(upstream, monkeypatch):
    root, bodies, _, wheel, deb = upstream
    original = module.read
    requested = []
    monkeypatch.setattr(module, 'read', lambda url: requested.append(url) or original(url))
    module.fetch(root / 'dist', root)
    assert {p.name for p in (root / 'dist').iterdir()} == {wheel}
    assert not any(url.endswith(deb) for url in requested)
    assert (root / 'dist' / wheel).read_bytes() == bodies[wheel]


def test_debian_consumer_fetches_only_verified_upstream_deb(upstream):
    root, bodies, _, wheel, deb = upstream
    module.fetch(root / 'dist', root, artifacts=('deb',))
    assert {p.name for p in (root / 'dist').iterdir()} == {deb}
    assert (root / 'dist' / deb).read_bytes() == bodies[deb]
