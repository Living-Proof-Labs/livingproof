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
@pytest.mark.parametrize('state', ['new', 'installed', 'missing-dependency'])
def test_registered_cli_uses_shared_installer(monkeypatch, name, state):
    repository = 'example/' + name
    monkeypatch.setitem(pm.REGISTRY, name, (repository, name))
    monkeypatch.setitem(pm.RECOGNIZED_PLUGINS, name, 'check')
    monkeypatch.setattr(pm, 'context', lambda: 'wheel')
    monkeypatch.setattr(pm, 'inspect_plugin', lambda _: pm.PluginStatus(
        name, 'installed' if state == 'installed' else 'not_installed', '1.0.0'))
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
        if state == 'installed':
            pytest.fail('matching installed version fetched')
        if '/livingproof-common/' in url:
            pm.fail('Common release not found')
        if url.endswith('/tags/v1.0.0'):
            return json.dumps(release).encode()
        if url.endswith('/SHA256SUMS'):
            return f'{hashlib.sha256(raw).hexdigest()}  {wheel}\n'.encode()
        assert url == prefix + wheel
        return raw
    def version(_):
        if state == 'missing-dependency':
            raise pm.metadata.PackageNotFoundError(pm.COMMON)
        return '1.0.0'
    monkeypatch.setattr(pm, 'request', request)
    monkeypatch.setattr(pm.metadata, 'version', version)
    monkeypatch.setattr(pm.metadata, 'requires', lambda _: ['livingproof-common==1.0.0'])
    monkeypatch.setattr(pm.subprocess, 'run', lambda *a, **k: pytest.fail('unexpected mutation'))
    args = ['plugins', 'install', name, '--version', '1.0.0']
    if state != 'installed':
        args.append('--dry-run')
    result = CliRunner().invoke(main, args)
    if state == 'missing-dependency':
        assert result.exit_code == 1
        assert 'Common release not found' in result.output
    else:
        assert result.exit_code == 0, result.output
        if state == 'installed':
            assert not calls
            assert 'no fetch or installation' in result.output
        else:
            assert 'Dry run: verified plan' in result.output
            assert not any('/livingproof-common/' in url for url in calls)
