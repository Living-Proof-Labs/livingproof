# SPDX-License-Identifier: Apache-2.0
"""Exercise producer/consumer record compatibility without a registry publication."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tomllib

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('arch,machine', [('amd64', 'x86_64'), ('arm64', 'aarch64')])
def test_actual_root_record_consumed_without_combined_lookup(tmp_path, monkeypatch, arch, machine):
    # Execute the real registry-record producer, mocking only Docker transport.
    for file in ('tests/registry/test_anonymous.py', 'tests/installed/test_distributions.py',
                 'tools/probe_arguments.py', 'uv.lock'):
        target = tmp_path / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / file).read_bytes())
    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'livingproof-1.0.0-py3-none-any.whl').touch()
    config = b'{"architecture":"' + arch.encode() + b'"}'
    image_id = 'sha256:' + hashlib.sha256(config).hexdigest()
    with tarfile.open(dist / f'image-{arch}.tar', 'w') as archive:
        for name, data in [('config.json', config), ('manifest.json', json.dumps([{'Config': 'config.json'}]).encode())]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    monkeypatch.setenv('VERSION', '1.0.0')
    monkeypatch.setenv('REGISTRY_IMAGES', 'true')
    producer = load(tmp_path / 'tests/registry/test_anonymous.py', 'registry_producer')
    monkeypatch.setattr(producer.platform, 'machine', lambda: machine)
    def docker_output(args, **kwargs):
        if args[:2] == ['docker', 'pull']:
            return 'Digest: sha256:' + 'a' * 64 + '\n'
        if '--version' in args:
            return 'livingproof, version 1.0.0\n'
        if '{{.Architecture}}' in args:
            return arch
        if '{{.Id}}' in args:
            return image_id
        if '-c' in args:
            return '1.0.0\n'
        pytest.fail(f'Unexpected Docker command: {args}')
    monkeypatch.setattr(producer.subprocess, 'check_output', docker_output)
    registry_commands = []
    monkeypatch.setattr(producer.subprocess, 'run', lambda args, **kw: registry_commands.append(args))
    producer.test_anonymous_native_registry('', 'root')
    reporter = next(p['version'] for p in tomllib.loads((tmp_path / 'uv.lock').read_text())['package']
                    if p['name'] == 'livingproof-reporter')
    expected = f'EXPECTED_REPORTER_VERSION={reporter}'
    probe, = [args for args in registry_commands if '/probe.py' in args]
    assert probe[probe.index(expected) - 1] == '-e'
    assert 'ghcr.io/living-proof-labs/livingproof@sha256:' + 'a' * 64 in probe
    record = (tmp_path / f'artifacts/registry-{arch}.json').read_bytes()
    assert set(json.loads(record)) == {'root'}
    (dist / f'registry-{arch}.json').write_bytes(record)
    consumer = load(tmp_path / 'tests/installed/test_distributions.py', 'registry_consumer')
    cases = consumer.test_saved_container.pytestmark[0].args[1]
    assert cases == [('', 'root')]
    commands = []
    def consumer_run(args, **kw):
        commands.append(args)
        # The image-version check prints the image's LIVINGPROOF_IMAGE_VERSION and livingproof version.
        if any('LIVINGPROOF_IMAGE_VERSION' in arg for arg in args):
            return '1.0.0 1.0.0\n'
        return 'report verifier'
    monkeypatch.setattr(consumer, 'run', consumer_run)
    for variant, mode in cases:
        consumer.test_saved_container(variant, mode)
    assert commands[0] == ['docker', 'pull', json.loads(record)['root']['image']]
    assert all('-reporting' not in ' '.join(args) for args in commands)
    probe, = [args for args in commands if '/probe.py' in args]
    assert probe[probe.index(expected) - 1] == '-e'
    version_check, = [args for args in commands if any('LIVINGPROOF_IMAGE_VERSION' in a for a in args)]
    assert json.loads(record)['root']['image'] in version_check
    monkeypatch.delenv('REGISTRY_IMAGES')
    local = load(tmp_path / 'tests/installed/test_distributions.py', 'local_consumer')
    assert local.test_saved_container.pytestmark[0].args[1] == [('', 'root')]


def test_stable_manual_keeps_release_gates_without_combined_image():
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    manual = jobs['stable-manual']
    assert manual['needs'] == [
        'release', 'assets', 'publish', 'consume-public', 'integration']
    assert "needs.publish.result == 'success'" in manual['if']
    script = '\n'.join(step.get('run', '') for step in manual['steps'])
    assert 'tools/released_manual.py published' in script
    assert 'sha256sum --ignore-missing -c SHA256SUMS-amd64' in script
    assert 'docker load -i dist/image-amd64.tar' in script
    assert 'reporting-image' not in script
    assert 'task test:docs' in script
