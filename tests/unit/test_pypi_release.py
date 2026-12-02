# SPDX-License-Identifier: Apache-2.0
import hashlib
import importlib.util
import io
from pathlib import Path
import tarfile
from zipfile import ZipFile

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def publisher(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))
    spec = importlib.util.spec_from_file_location('pypi_release', ROOT / 'tools/pypi_release.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def release(publisher, tmp_path):
    version = '2.2.6'
    wheel, sdist = publisher.release_names(version)
    assets = {wheel: b'original wheel', sdist: b'original source'}
    expected = ''.join(
        f'{hashlib.sha256(content).hexdigest()}  {filename}\n'
        for filename, content in assets.items()
    )
    assets['SHA256SUMS'] = expected.encode()
    for filename, content in assets.items():
        (tmp_path / filename).write_bytes(content)
    record = {'assets': [
        {'name': filename, 'digest': f'sha256:{hashlib.sha256(content).hexdigest()}',
         'state': 'uploaded'}
        for filename, content in assets.items()
    ]}
    return version, tmp_path, expected, record


def test_original_wheel_and_source_are_selected(publisher, release):
    version, path, expected, record = release
    assert publisher.verified_checksums(path, version, record) == expected


@pytest.mark.parametrize('version', ['0.0.0', '2.2.6-rc1', '02.2.6', 'v2.2.6', '../2.2.6'])
def test_not_an_existing_stable_version(publisher, version):
    with pytest.raises(ValueError):
        publisher.release_names(version)


@pytest.mark.parametrize('target', ['wheel', 'source', 'checksum'])
def test_changes_cannot_replace_immutable_downloads(publisher, release, target):
    version, path, _, record = release
    names = dict(zip(('wheel', 'source'), publisher.release_names(version), strict=True))
    (path / names.get(target, 'SHA256SUMS')).write_bytes(b'changed')
    with pytest.raises(ValueError, match='immutable GitHub release digest'):
        publisher.verified_checksums(path, version, record)


def test_an_authentic_manifest_must_still_cover_the_source(publisher, release):
    version, path, expected, record = release
    manifest = (expected.splitlines()[0] + '\n').encode()
    (path / 'SHA256SUMS').write_bytes(manifest)
    record['assets'][-1]['digest'] = f'sha256:{hashlib.sha256(manifest).hexdigest()}'
    with pytest.raises(ValueError, match='does not match both'):
        publisher.verified_checksums(path, version, record)


def test_symlinked_artifact_is_rejected(publisher, release):
    version, path, _, record = release
    wheel, sdist = (path / name for name in publisher.release_names(version))
    wheel.unlink()
    wheel.symlink_to(sdist)
    with pytest.raises(ValueError, match='ordinary release file'):
        publisher.verified_checksums(path, version, record)


def test_extra_files_are_not_implicitly_selected(publisher, release):
    version, path, _, record = release
    (path / 'livingproof_2.2.6_all.deb').write_bytes(b'extra')
    with pytest.raises(ValueError, match='Expected only the Living Proof wheel'):
        publisher.verified_checksums(path, version, record)


def test_source_provenance_is_bound_to_the_wheel(tmp_path, publisher):
    version = '2.2.8'
    wheel, sdist = publisher.release_names(version)
    member = 'livingproof/_build_provenance.json'
    with ZipFile(tmp_path / wheel, 'w') as archive:
        archive.writestr(member, '{"commit":"a"}')
    for commit in ('a', 'b'):
        with tarfile.open(tmp_path / sdist, 'w:gz') as archive:
            payload = f'{{"commit":"{commit}"}}'.encode()
            info = tarfile.TarInfo(f'livingproof-{version}/src/{member}')
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        if commit == 'a':
            publisher.source_provenance(tmp_path, version)
        else:
            with pytest.raises(ValueError, match='Source provenance differs'):
                publisher.source_provenance(tmp_path, version)


def test_the_automatic_draft_binds_exact_handoff_and_publisher():
    workflow = yaml.load(
        (ROOT / '.github/workflows/publish-pypi.yml').read_text(),
        Loader=yaml.BaseLoader,
    )
    assert set(workflow['on']) == {'workflow_dispatch'}
    assert workflow['permissions'] == {}
    relay = yaml.load(
        (ROOT / '.github/workflows/dispatch-pypi.yml').read_text(), Loader=yaml.BaseLoader,
    )
    upstream = yaml.load(
        (ROOT / '.github/workflows/verify.yml').read_text(), Loader=yaml.BaseLoader,
    )
    assert relay['on']['workflow_run'] == {
        'workflows': [upstream['name']], 'branches': ['main'], 'types': ['completed'],
    }
    identify, dispatch = (relay['jobs'][name] for name in ('identify', 'dispatch'))
    assert "workflow_run.event == 'push'" in identify['if']
    assert "workflow_run.conclusion == 'success'" in identify['if']
    assert dispatch['permissions'] == {'actions': 'write', 'contents': 'read'}
    assert dispatch['steps'][0]['uses'].endswith(
        '/dispatch-pypi@03e25e8967c9c9ba482cc2742040348988081bca'
    )
    prepare = workflow['jobs']['prepare']
    assert prepare['permissions'] == {'actions': 'read', 'contents': 'read'}
    assert "github.ref == 'refs/heads/main' && github.ref_protected" in prepare['if']
    assert "github.actor == 'github-actions[bot]'" in prepare['if']

    download_source, metadata, install, checksum = prepare['steps'][2:6]
    assert 'tools.pypi_handoff authenticate' in download_source['run']
    assert metadata['uses'].endswith(
        '/check-pypi-metadata@75fd9fa12193002657426e4dcd61611e1efa41f5'
    )
    assert metadata['with'] == {'packages-dir': '${{ runner.temp }}/release-distributions'}
    assert not ({'if', 'continue-on-error'} & metadata.keys())
    assert 'twine' not in install['run']
    assert 'uv --no-config --no-cache pip install' in install['run']
    assert 'livingproof-$RELEASE_VERSION-py3-none-any.whl' in install['run']
    assert 'livingproof-$RELEASE_VERSION.tar.gz' in install['run']
    assert 'livingproof-capability-report: not installed' in install['run']
    assert 'No packages are installed automatically' in install['run']
    assert 'cmp "$RUNNER_TEMP/pypi-checksums" "$RUNNER_TEMP/pypi-tested"' in checksum['run']

    publish = workflow['jobs']['publish']
    assert publish['needs'] == 'prepare'
    assert publish['permissions'] == {'id-token': 'write'}
    assert publish['environment']['name'] == 'pypi'
    download, guard, upload = publish['steps']
    assert download['with']['artifact-ids'] == '${{ needs.prepare.outputs.artifact-id }}'
    assert guard['uses'].endswith('/verify-pypi@03e25e8967c9c9ba482cc2742040348988081bca')
    assert guard['with']['checksums'] == '${{ needs.prepare.outputs.checksums }}'
    assert upload['uses'] == 'pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086'
    assert upload['with'] == {'packages-dir': 'pypi-dist/'}
    assert not any({'run', 'if', 'continue-on-error'} & step.keys() for step in publish['steps'])
