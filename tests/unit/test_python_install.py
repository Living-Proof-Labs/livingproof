# SPDX-License-Identifier: Apache-2.0
import hashlib
import io
import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from livingproof.cli import main
from livingproof import python_install as installer


def report(name='example', version='1.0', requirements=()):
    filename = f'{name}-{version}-py3-none-any.whl'
    return {'version': '1', 'install': [{
        'metadata': {'name': name, 'version': version, 'requires_dist': requirements},
        'download_info': {'url': f'https://files.pythonhosted.org/packages/{filename}',
                          'archive_info': {'hashes': {'sha256': hashlib.sha256(b'wheel').hexdigest()}}}
    }]}


@pytest.mark.parametrize('name,version', [('../a', '1'), ('https://x/a', '1'),
    ('--flag', '1'), ('a[extra]', '1'), ('a', '>=1'), ('a', '1.*')])
def test_reject_input_before_pip(monkeypatch, name, version):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    with pytest.raises(ValueError):
        installer.install_python(name, version)


def test_normalized_name():
    assert installer.identity('Example_Package', '1.0RC1') == ('example-package', '1.0rc1')


@pytest.mark.parametrize('before, candidate', [
    ({'livingproof': ('1', ('example<1',))}, report()),
    ({'retained': ('2', ())}, report('retained', '3')),
    ({'retained': ('2', ('missing>=1',))}, report()),
    ({}, report(requirements=['missing>=1'])),
    ({}, report(requirements=['dep @ https://example.org/x.whl'])),
])
def test_whole_environment_conflicts_before_download(tmp_path, monkeypatch, before, candidate):
    monkeypatch.setattr(installer, 'urlopen', lambda *a, **k: pytest.fail('download'))
    with pytest.raises(ValueError):
        installer.stage_plan(candidate, before, 'example', '1.0', tmp_path)


def test_download_hash_and_locked_plan(tmp_path, monkeypatch):
    class Response(io.BytesIO):
        def geturl(self):
            return 'https://files.pythonhosted.org/packages/example-1.0-py3-none-any.whl'
    monkeypatch.setattr(installer, 'urlopen', lambda *a, **k: Response(b'wheel'))
    lines = installer.stage_plan(report(), {'example': ('1.0', ('local-only>=1',))},
                                 'example', '1.0', tmp_path)
    assert len(lines) == 1 and '--hash=sha256:' in lines[0]
    assert (tmp_path / 'example-1.0-py3-none-any.whl').read_bytes() == b'wheel'
    bad = report()
    bad['install'][0]['download_info']['archive_info']['hashes']['sha256'] = '0' * 64
    other = tmp_path / 'other'
    other.mkdir()
    with pytest.raises(ValueError, match='checksum'):
        installer.stage_plan(bad, {}, 'example', '1.0', other)


@pytest.mark.parametrize('url', ['https://evil.test/a.whl', 'file:///a.whl',
                               'https://files.pythonhosted.org/a.tar.gz'])
def test_wrong_source_or_not_wheel(tmp_path, url):
    candidate = report()
    candidate['install'][0]['download_info']['url'] = url
    with pytest.raises(ValueError):
        installer.stage_plan(candidate, {}, 'example', '1.0', tmp_path)


def test_user_entry_preflight_retained_requirements_and_offline_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
    before = {'livingproof': ('2', ('click==8.5.1',)), 'click': ('8.5.1', ())}
    monkeypatch.setattr(installer, 'snapshot', lambda: before)
    calls = []
    def fake_pip(args):
        calls.append(args)
        if '--dry-run' in args:
            if '--no-deps' not in args:
                assert 'click==8.5.1' in Path(args[args.index('-r') + 1]).read_text()
                assert 'livingproof==2' in Path(args[args.index('-c') + 1]).read_text()
            Path(args[args.index('--report') + 1]).write_text(json.dumps(report()))
        else:
            assert '--no-index' in args and '--no-deps' in args and '--require-hashes' in args
    monkeypatch.setattr(installer, 'pip', fake_pip)
    monkeypatch.setattr(installer, 'stage_plan', lambda *a: ['fixture --hash=sha256:abc\n'])
    result = CliRunner().invoke(main, ['install', 'example', '--version', '1.0'])
    assert result.exit_code == 0, result.output
    assert len(calls) == 3


def test_missing_version_and_existing_commands():
    runner = CliRunner()
    assert runner.invoke(main, ['install', 'example']).exit_code != 0
    assert runner.invoke(main, ['plugins', 'install', '--help']).exit_code == 0
    assert '--version' in runner.invoke(main, ['install', '--help']).output


def test_pip_is_current_interpreter_and_no_configuration(monkeypatch):
    def run(args, **kwargs):
        assert args[:4] == [installer.sys.executable, '-I', '-m', 'pip']
        assert kwargs['env']['PIP_CONFIG_FILE'] == installer.os.devnull
        assert 'PIP_EXTRA_INDEX_URL' not in kwargs['env']
        return type('Result', (), {'returncode': 0})()
    monkeypatch.setenv('PIP_EXTRA_INDEX_URL', 'https://not-pypi.invalid')
    monkeypatch.setattr(installer.subprocess, 'run', run)
    installer.pip(['--version'])


def test_preflight_detects_concurrent_installer_without_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
    snapshots = iter([{}, {'other': ('1', ())}])
    monkeypatch.setattr(installer, 'snapshot', lambda: next(snapshots))
    def planning_only(args):
        assert '--dry-run' in args
        Path(args[args.index('--report') + 1]).write_text(json.dumps(report()))
    monkeypatch.setattr(installer, 'pip', planning_only)
    monkeypatch.setattr(installer, 'stage_plan', lambda *a: ['fixture\n'])
    result = CliRunner().invoke(main, ['install', 'example', '--version', '1.0'])
    assert result.exit_code == 1 and 'changed during preflight' in result.output


def test_unchanged_installed_version_is_not_provenance(tmp_path):
    with pytest.raises(ValueError, match='exact requested'):
        installer.stage_plan({'version': '1', 'install': []},
                             {'example': ('1.0', ())}, 'example', '1', tmp_path)
