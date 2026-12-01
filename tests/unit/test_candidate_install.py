# SPDX-License-Identifier: Apache-2.0
import email
import hashlib
import json
from types import SimpleNamespace
import zipfile

from click.testing import CliRunner
import pytest

from livingproof.cli import main
from livingproof import plugin_management as pm


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    wheel = tmp_path / 'capability_verifier-0.0.0-py3-none-any.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('capability_verifier-0.0.0.dist-info/METADATA',
                         'Metadata-Version: 2.1\nName: capability-verifier\nVersion: 0.0.0\n'
                         'Requires-Python: >=3.12\nRequires-Dist: livingproof-common==1.0.0\n')
    plan = {'format': 'livingproof-verifier-candidate-1', 'source_commit': 'a' * 40,
            'version': '0.0.0', 'packages': [
                {'name': 'capability-verifier', 'version': '0.0.0', 'wheel': wheel.name,
                 'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest()},
                {'name': 'livingproof-common', 'version': '1.0.0'}]}
    common = SimpleNamespace(version='1.0.0', metadata=email.message_from_string(
        'Name: livingproof-common\nVersion: 1.0.0\n'))
    def distribution(name):
        if name == 'livingproof-common':
            return common
        raise pm.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(pm.metadata, 'distribution', distribution)
    monkeypatch.setattr(pm.metadata, 'distributions', lambda: [common])
    monkeypatch.setattr(pm, 'context', lambda: 'wheel')
    monkeypatch.setattr(pm, 'request', lambda *a: pytest.fail('network attempted'))
    monkeypatch.setattr(pm.subprocess, 'run', lambda *a, **kw: pytest.fail('install attempted'))
    return tmp_path, plan


def invoke(candidate, *, digest=None, source='a' * 40):
    root, plan = candidate
    path = root / 'candidate.json'
    path.write_text(json.dumps(plan))
    return CliRunner().invoke(main, ['plugins', 'install', 'capability-verifier',
        '--candidate', str(path), '--manifest-sha256', digest or hashlib.sha256(path.read_bytes()).hexdigest(),
        '--source-commit', source, '--version', '0.0.0', '--dry-run'])


def test_offline_preflight_preserves_common_without_wheel(candidate):
    result = invoke(candidate)
    assert result.exit_code == 0, result.output
    assert 'Preserve installed: livingproof-common' in result.output


@pytest.mark.parametrize('damage', ['hash', 'source', 'missing', 'duplicate', 'path',
                                    'wheel-hash', 'incompatible', 'url', 'symlink'])
def test_refuse_before_install(candidate, damage):
    root, plan = candidate
    package = plan['packages'][0]
    if damage == 'missing':
        plan['packages'].pop()
    elif damage == 'duplicate':
        plan['packages'].append(dict(package))
    elif damage == 'path':
        package['wheel'] = '../' + package['wheel']
    elif damage == 'wheel-hash':
        package['sha256'] = '0' * 64
    elif damage == 'incompatible':
        plan['packages'][1]['version'] = '2.0.0'
    elif damage == 'url':
        with zipfile.ZipFile(root / package['wheel'], 'w') as archive:
            archive.writestr('capability_verifier-0.0.0.dist-info/METADATA',
                'Name: capability-verifier\nVersion: 0.0.0\n'
                'Requires-Dist: livingproof-common @ https://example.invalid/common.whl\n')
        package['sha256'] = hashlib.sha256((root / package['wheel']).read_bytes()).hexdigest()
    elif damage == 'symlink':
        path = root / package['wheel']
        path.rename(root / 'actual.whl')
        path.symlink_to(root / 'actual.whl')
    result = invoke(candidate, digest='0' * 64 if damage == 'hash' else None,
                    source='b' * 40 if damage == 'source' else 'a' * 40)
    assert result.exit_code != 0


def test_candidate_options_do_not_change_reporter_path(monkeypatch):
    calls = []
    monkeypatch.setattr(pm, 'install', lambda *args: calls.append(args))
    result = CliRunner().invoke(main, ['plugins', 'install', pm.REPORTER, '--version', '4.0.11'])
    assert result.exit_code == 0
    assert calls == [(pm.REPORTER, '4.0.11', False)]
