# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
from io import BytesIO
import zipfile

from click.testing import CliRunner
import pytest

from livingproof.cli import main
from livingproof import plugin_management as pm


@pytest.mark.parametrize('name', ['example-analyzer', 'example-checker'])
@pytest.mark.parametrize('state', ['new', 'installed', 'missing-dependency', 'broken-installed', 'wrong-version', 'inactive'])
def test_registered_cli_uses_shared_installer(monkeypatch, tmp_path, name, state):
    repository = 'example/' + name
    monkeypatch.setitem(pm.REGISTRY, name, (repository, name, 'check'))
    monkeypatch.setattr(pm, 'context', lambda: 'wheel')
    # Real discoverable distribution metadata and entry point, not a status stub.
    monkeypatch.syspath_prepend(str(tmp_path))
    if state in {'installed', 'broken-installed', 'wrong-version', 'inactive'}:
        dist = tmp_path / (name.replace('-', '_') + '-1.0.0.dist-info')
        dist.mkdir()
        requirement = 'fixture-dependency==1.0.0'
        if state == 'inactive':
            requirement += '; python_version < "2"'
        (dist / 'METADATA').write_text(
            f'Name: {name}\nVersion: 1.0.0\nRequires-Dist: {requirement}\n')
        (dist / 'entry_points.txt').write_text(
            '[livingproof.capability.commands]\ncheck = fixture_command:command\n')
        (tmp_path / 'fixture_command.py').write_text(
            'import click\n@click.command()\ndef command(): pass\n')
        if state in {'installed', 'wrong-version'}:
            dep = tmp_path / 'fixture_dependency-1.0.0.dist-info'
            dep.mkdir()
            dep_version = '2.0.0' if state == 'wrong-version' else '1.0.0'
            (dep / 'METADATA').write_text(f'Name: fixture-dependency\nVersion: {dep_version}\n')
        status = pm.inspect_plugin(name)
        assert status.state == ('installed' if state in {'installed', 'inactive'} else 'unusable')
    wheel = name.replace('-', '_') + '-1.0.0-py3-none-any.whl'
    stream = BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr(name + '.dist-info/METADATA',
            f'Name: {name}\nVersion: 1.0.0\nRequires-Dist: livingproof-common==1.0.0\n')
    raw = stream.getvalue()
    prefix = f'https://github.com/{repository}/releases/download/v1.0.0/'
    release = {'tag_name': 'v1.0.0', 'assets': [
        {'name': file, 'browser_download_url': prefix + file}
        for file in [wheel, 'SHA256SUMS']]}
    calls = []
    def request(url):
        calls.append(url)
        if state in {'installed', 'inactive'}:
            pytest.fail('matching installed version fetched')
        if '/livingproof-common/' in url:
            pm.fail('Common release not found')
        if url.endswith('/tags/v1.0.0'):
            return json.dumps(release).encode()
        if url.endswith('/SHA256SUMS'):
            return f'{hashlib.sha256(raw).hexdigest()}  {wheel}\n'.encode()
        assert url == prefix + wheel
        return raw
    actual_version = pm.metadata.version
    def version(package):
        if package != pm.COMMON:
            return actual_version(package)
        if state == 'missing-dependency':
            raise pm.metadata.PackageNotFoundError(pm.COMMON)
        return '1.0.0'
    monkeypatch.setattr(pm, 'request', request)
    monkeypatch.setattr(pm.metadata, 'version', version)
    monkeypatch.setattr(pm.metadata, 'requires', lambda _: ['livingproof-common==1.0.0'])
    monkeypatch.setattr(pm.subprocess, 'run', lambda *a, **k: pytest.fail('unexpected mutation'))
    args = ['plugins', 'install', name, '--version', '1.0.0']
    if state not in {'installed', 'inactive'}:
        args.append('--dry-run')
    result = CliRunner().invoke(main, args)
    if state == 'missing-dependency':
        assert result.exit_code == 1
        assert 'Common release not found' in result.output
    else:
        assert result.exit_code == 0, result.output
        if state in {'installed', 'inactive'}:
            assert not calls
            assert 'no fetch or installation' in result.output
        else:
            assert 'Dry run: verified plan' in result.output
            assert not any('/livingproof-common/' in url for url in calls)


@pytest.mark.parametrize('version', ['https://example.invalid/pkg', '../1.0.0', 'main'])
def test_invalid_pin_refused_before_local_shortcut(monkeypatch, version):
    monkeypatch.setattr(pm, 'context', lambda: 'wheel')
    monkeypatch.setattr(pm, 'inspect_plugin', lambda _: pytest.fail('invalid pin inspected'))
    monkeypatch.setattr(pm, 'request', lambda _: pytest.fail('invalid pin fetched'))
    result = CliRunner().invoke(main, ['plugins', 'install', pm.REPORTER, '--version', version])
    assert result.exit_code == 1
    assert 'Version must be a release version' in result.output
