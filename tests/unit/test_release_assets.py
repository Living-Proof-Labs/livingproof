# SPDX-License-Identifier: Apache-2.0
"""Routine releases keep packages/evidence and gate archive removal on registry tests."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = spec_from_file_location('release_assets', ROOT / 'tools/release_assets.py')
module = module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.fixture
def required_assets(tmp_path):
    output = tmp_path / 'out'
    output.mkdir()
    names = ['livingproof-1.0.0-py3-none-any.whl', 'livingproof-1.0.0.tar.gz']
    names += [f'{stem}-{arch}.{suffix}' for stem in ('compatibility', 'registry')
              for arch in ('amd64', 'arm64') for suffix in ('json', 'md')]
    for name in [*names, 'image-amd64.tar', 'reporting-image-arm64.tar',
                 'livingproof_common-1.0.51-py3-none-any.whl',
                 'python3-livingproof-common_1.0.51_all.deb']:
        (output / name).write_text(name)
    return output, names


@pytest.mark.parametrize('state', ['missing', 'amd64-only', 'mismatch', 'passed', 'wrong-version', 'no-report'])
def test_debian_assets_need_both_native_proofs(required_assets, tmp_path, state, capsys):
    output, required = required_assets
    downloads = tmp_path / 'debian'
    downloads.mkdir()
    name = 'livingproof_1.0.0_all.deb'
    candidate = downloads / (name if state != 'wrong-version' else 'livingproof_1.0.1_all.deb')
    # A stray Debian file in required inputs must never be included by glob.
    (output / 'livingproof_1.0.2_all.deb').write_bytes(b'unproven')
    if state != 'missing':
        candidate.write_bytes(b'candidate')
        proof = f'{module.checksum(candidate)}  {candidate.name}\n'
        (downloads / 'debian-sha256-amd64').write_text(proof)
        if state != 'amd64-only':
            (downloads / 'debian-sha256-arm64').write_text(
                proof if state != 'mismatch' else proof.replace('  ', ' other '))
    optional_reports = [f'debian-compatibility-{arch}.{suffix}' for arch in ('amd64', 'arm64')
                        for suffix in ('json', 'md')]
    for filename in optional_reports:
        if state != 'no-report' or filename != 'debian-compatibility-arm64.json':
            (downloads / filename).write_text(filename)
    expected = [*required, name, *optional_reports] if state == 'passed' else required
    assert {p.name for p in module.assemble(output, downloads)} == {*expected, 'SHA256SUMS'}
    checksums = (output / 'SHA256SUMS').read_text()
    assert {line.split()[1] for line in checksums.splitlines()} == set(expected)
    assert (output / 'image-amd64.tar').exists()
    assert ('::warning::' in capsys.readouterr().err) is (state != 'passed')
    if state == 'passed':
        assert (output / name).read_bytes() == candidate.read_bytes()


def test_missing_native_registry_evidence_stays_fatal(required_assets):
    output, _ = required_assets
    (output / 'registry-arm64.md').unlink()
    with pytest.raises(ValueError, match='Missing registry evidence for arm64'):
        module.assemble(output)


def test_python_only_release_manifest_is_accepted_by_pypi(required_assets, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))
    from pypi_release import verified_checksums
    output, _ = required_assets
    shipped = module.assemble(output, tmp_path / 'missing-debian')
    downloaded = tmp_path / 'receiver'
    downloaded.mkdir()
    names = ['livingproof-1.0.0-py3-none-any.whl', 'livingproof-1.0.0.tar.gz', 'SHA256SUMS']
    record = {'assets': [{'name': path.name, 'digest': f'sha256:{module.checksum(path)}',
                          'state': 'uploaded'} for path in shipped]}
    for name in names:
        shutil.copyfile(output / name, downloaded / name)
    assert {line.split()[1] for line in verified_checksums(
        downloaded, '1.0.0', record).splitlines()} == set(names[:2])


def test_registry_verification_gates_publication_without_permission_expansion():
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    assert jobs['registry']['needs'] == ['release', 'assets', 'integration']
    assert jobs['manifest']['needs'] == ['release', 'registry']
    assert jobs['registry-consumption']['needs'] == ['release', 'manifest']
    assert 'registry-consumption' in jobs['publish']['needs']
    steps = jobs['publish']['steps']
    publish_step, = [
        step for step in steps
        if str(step.get('uses', '')).startswith(
            'Living-Proof-Labs/release-action/.github/actions/publish-draft-release@'
        )
    ]
    assert publish_step['with']['asset-policy'] == 'strict'
    assert publish_step['with']['assets'] == '${{ steps.public-assets.outputs.assets }}'
    assemble_step, = [s for s in steps if s.get('id') == 'public-assets']
    assert 'tools/release_assets.py' in assemble_step['run']
    optional = [s for s in steps if s.get('name', '').startswith('Read optional')]
    assert len(optional) == 2 and all(s['continue-on-error'] is True for s in optional)
    for name, job in jobs.items():
        if name not in ('registry', 'manifest'):
            assert job.get('permissions', {}).get('packages') != 'write'
    packages = (ROOT / '.github/workflows/packages.yml').read_text()
    assert '!dist/*.deb' in packages
    assert 'retention-days: 14' in packages


def test_consumers_fetch_common_from_upstream_not_root_release():
    workflow = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    steps = workflow['consume-public']['steps']
    commands = '\n'.join(s.get('run', '') for s in steps)
    assert 'task test:installed' in commands
    task = (ROOT / 'Taskfile.yml').read_text().split('  test:installed:', 1)[1].split('  test:devcontainer:', 1)[0]
    assert 'tools/fetch_common.py --all' not in task
    assert 'tools/fetch_common.py --deb' in task.split('  test:debian:', 1)[1]
    assert "-m 'not debian'" in task and '-m debian' in task
    assert 'common_assets' not in commands
    packages = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']
    assert any(s.get('run') == 'task test:installed' for s in packages['consume']['steps'])
    assert not any('fetch_common.py --deb' in s.get('run', '') for s in packages['build']['steps'])


def test_optional_debian_failures_cannot_gate_the_pypi_relay():
    native = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']
    main = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    optional_jobs = [native['debian-build'], native['debian-proof'], main['consume-public-debian']]
    assert all(job['continue-on-error'] is True and job['timeout-minutes'] <= 15
               for job in optional_jobs)
    build, probe, public = optional_jobs
    assert probe['if'] == "needs.debian-build.outputs.available == 'true'"
    upload, = [s for s in probe['steps'] if s.get('with', {}).get('name', '').startswith(
        'debian-tested-')]
    assert 'github.run_attempt' in upload['with']['name']
    assert 'if' not in upload and upload.get('continue-on-error', False) is False
    assert any('task test:debian' in s.get('run', '') and 'sha256sum -c' in s.get('run', '')
               for s in probe['steps'])
    assert 'debian-build' not in native['consume']['needs']
    assert 'debian-proof' not in native['consume']['needs']
    assert 'consume-public-debian' not in main['stable-manual']['needs']
    for job in (native['consume'], main['consume-public']):
        required = next(s for s in job['steps'] if s.get('run') == 'task test:installed')
        assert not required.get('if') and not required.get('continue-on-error')
        assert not any('task test:debian' in step.get('run', '') for step in job['steps'])
    assert any('task package:debian' in s.get('run', '') for s in build['steps'])
    assert not any('task package:debian' in s.get('run', '') for s in native['build']['steps'])
    assert any('task test:debian' in s.get('run', '') for s in public['steps'])
    downloads = next(s for s in main['consume-public']['steps']
                     if s.get('name') == 'Download public assets anonymously')
    assert '.deb' not in downloads['run']
    assert 'registry-consumption' in main['publish']['needs']


def test_sequential_installed_suites_keep_each_others_evidence(tmp_path):
    spec = spec_from_file_location('installed_distributions',
                                  ROOT / 'tests/installed/test_distributions.py')
    suite = module_from_spec(spec)
    spec.loader.exec_module(suite)
    python_names = {'wheel-source', 'root-image'}
    debian_names = {'debian-12-slim', 'debian-13-slim', 'ubuntu-24.04'}
    records = tmp_path / 'compatibility'
    records.mkdir()
    for name in python_names | debian_names:
        (records / f'{name}.json').touch()
    suite.clear_probe_records(records, {False})
    assert {p.stem for p in records.iterdir()} == debian_names
    for name in python_names:
        (records / f'{name}.json').touch()
    suite.clear_probe_records(records, {True})
    assert {p.stem for p in records.iterdir()} == python_names
