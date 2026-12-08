# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import runpy

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('selector', ['image', 'build'])
def test_released_config_only_replaces_selector(tmp_path, monkeypatch, selector):
    config = runpy.run_path(str(ROOT / 'tools/development_image.py'))['configuration']
    original = json.loads((ROOT / '.devcontainer/devcontainer.json').read_text())
    if selector == 'build':
        original.pop('image', None)
        original['build'] = {'dockerfile': '../Dockerfile', 'target': 'development'}
    source = tmp_path / 'source'
    (source / '.devcontainer').mkdir(parents=True)
    (source / '.devcontainer/devcontainer.json').write_text(json.dumps(original))
    monkeypatch.setitem(config.__globals__, 'ROOT', source)
    image = 'ghcr.io/living-proof-labs/livingproof@sha256:' + 'a' * 64
    target = tmp_path / 'devcontainer.json'
    config(image, target)
    expected = {k: v for k, v in original.items() if k != 'build'}
    assert json.loads(target.read_text()) == {**expected, 'image': image}
    for invalid in ('latest', 'ghcr.io/other/image@sha256:' + 'a' * 64):
        with pytest.raises(ValueError):
            config(invalid, target)
        assert json.loads(target.read_text()) == {**expected, 'image': image}


def test_release_and_candidate_use_saved_image_without_extra_authority():
    packages = (ROOT / '.github/workflows/packages.yml').read_text()
    assert packages.index('task dev:layer') < packages.index('development_image.py save')
    assert packages.index('development_image.py save') < packages.index('task dev:verify')
    assert packages.index('task images') < packages.index('task dev:layer')
    assert '"development-image-${ARCH}.tar"' in packages
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    assert jobs['development']['needs'] == 'verify'
    assert 'development-artifact-version' not in jobs['assets']['with']
    steps = jobs['development']['steps']
    assert any('development_image.py load amd64' in s.get('run', '') for s in steps)
    assert jobs['release']['if'] == (
        "github.event_name == 'push' && github.ref == 'refs/heads/main' "
        "&& needs.release-boundary.outputs.release-needed == 'true'")
    for name, job in jobs.items():
        if name not in ('registry', 'manifest'):
            assert job.get('permissions', {}).get('packages') != 'write'


def test_corrupt_candidate_archive_refuses_before_docker(tmp_path, monkeypatch):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location('development_image', ROOT / 'tools/development_image.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'development-image-amd64.tar').write_bytes(b'tampered')
    (dist / 'SHA256SUMS-amd64').write_text('a' * 64 + '  development-image-amd64.tar\n')
    monkeypatch.setattr(sys, 'argv', ['development_image.py', 'load', 'amd64', str(tmp_path / 'config.json')])
    monkeypatch.setattr(module.subprocess, 'run', lambda *args, **kwargs: pytest.fail('Must not load corrupt bytes'))
    with pytest.raises(ValueError, match='checksum mismatch'):
        module.main()
    assert not (tmp_path / 'config.json').exists()


def test_private_packaging_precedes_release_wheel_guard_and_runtime():
    workflow = (ROOT / '.github/workflows/packages.yml').read_text()
    assert workflow.index('task dev:package') < workflow.index('released_manual.py wheel')
    assert workflow.index('released_manual.py wheel') < workflow.index('task images')
    dockerfile = (ROOT / 'Dockerfile').read_text()
    assert 'FROM python-base AS packaging' in dockerfile
    assert ' AS development\n' in dockerfile
    assert 'FROM runtime AS final' in dockerfile


@pytest.mark.parametrize('field,value', [('commit', 'b' * 40), ('state', 'dirty')])
def test_release_wheel_refuses_wrong_embedded_identity(tmp_path, monkeypatch, field, value):
    import importlib.util
    import zipfile
    spec = importlib.util.spec_from_file_location('released_manual', ROOT / 'tools/released_manual.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    commit = 'a' * 40
    monkeypatch.setattr(module, 'git', lambda *args: '' if args[0] == 'status' else commit)
    record = {'distribution': 'livingproof', 'package_version': '1.2.3',
              'identity': {'commit': commit, 'state': 'clean'}}
    wheel = tmp_path / 'livingproof-1.2.3-py3-none-any.whl'
    def write():
        with zipfile.ZipFile(wheel, 'w') as archive:
            archive.writestr('livingproof/_build_provenance.json', json.dumps(record))
    write()
    module.wheel_provenance(tmp_path, '1.2.3', 'v1.2.3', commit)
    record['identity'][field] = value
    write()
    with pytest.raises(ValueError, match='exact clean checkout'):
        module.wheel_provenance(tmp_path, '1.2.3', 'v1.2.3', commit)


def test_archive_tag_requires_exact_loaded_image_id(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location('development_image', ROOT / 'tools/development_image.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tag = 'ghcr.io/living-proof-labs/livingproof:0.0.0-development-amd64'
    expected = 'sha256:' + 'a' * 64
    target = tmp_path / 'config.json'
    with pytest.raises(ValueError):
        module.configuration(tag, target)  # CLI config cannot authorize a mutable tag.
    monkeypatch.setattr(module.subprocess, 'check_output', lambda *a, **k: expected + '\n')
    module.configuration(tag, target, expected_id=expected)
    result = json.loads(target.read_text())
    assert result['image'] == tag and result['updateRemoteUserUID'] is True
    target.unlink()
    monkeypatch.setattr(module.subprocess, 'check_output', lambda *a, **k: 'sha256:' + 'b' * 64)
    with pytest.raises(ValueError, match='does not resolve'):
        module.configuration(tag, target, expected_id=expected)
    assert not target.exists()
