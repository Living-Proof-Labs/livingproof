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


HINT = 'NAME=VERSION'


@pytest.mark.parametrize('spec,expected', [
    ('example=1.0', ('example', '1.0')),
    ('Example_Package=1.0RC1', ('example-package', '1.0rc1')),
    ('example', ('example', None)),
])
def test_parse_name_version_and_bare_name(spec, expected):
    assert installer.parse_spec(spec) == expected


@pytest.mark.parametrize('spec', ['a==1.0', 'a===1.0', 'a=='])
def test_double_equals_rejected_with_hint(spec):
    with pytest.raises(ValueError, match=HINT) as error:
        installer.parse_spec(spec)
    assert ('Write a=1.0 instead' in str(error.value)) == (spec != 'a==')


@pytest.mark.parametrize('spec', ['a>=1', 'a<=1', 'a~=1', 'a!=1', 'a<2', 'a>1', 'a=1.*',
                                  'a=1,<2', 'a=^1', 'a[extra]=1', 'a=', 'a=1=2', '../a',
                                  'https://x/a', './a', '/tmp/a.whl', 'a @ https://x/a', '-flag',
                                  'a=1;x', 'a=1 ', ' a', 'a:1', 'a=x1', 'a==>1'])
def test_ranges_wildcards_extras_urls_paths_rejected_with_hint(spec):
    with pytest.raises(ValueError, match=HINT) as error:
        installer.parse_spec(spec)
    assert 'Write ' not in str(error.value)


@pytest.mark.parametrize('spec,fixed', [('six=v1.16.0', 'six=1.16.0'), ('six=V2', 'six=2')])
def test_v_prefix_rejected_with_hint(spec, fixed):
    with pytest.raises(ValueError, match=HINT) as error:
        installer.parse_spec(spec)
    assert f"no 'v' prefix. Write {fixed} instead" in str(error.value)


def test_duplicate_name_rejected_with_hint(monkeypatch):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    with pytest.raises(ValueError, match=f'six is named more than once. .*{HINT}'):
        installer.install_python(['six=1.16.0', 'Six=1.17.0'])


@pytest.mark.parametrize('specs', [['../a=1'], ['https://x/a'], ['a>=1'], ['a==1'],
                                   ['a=1', 'b==2'], ['a=1', 'A=2'], []])
def test_reject_input_before_pip(monkeypatch, specs):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    monkeypatch.setattr(installer, 'snapshot', lambda: pytest.fail('no environment read'))
    with pytest.raises(ValueError):
        installer.install_python(specs)


def test_cli_rejections_show_hint_before_any_change(monkeypatch):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    for spec in ['example==1.0', 'example>=1.0']:
        result = CliRunner().invoke(main, ['install', spec])
        assert result.exit_code != 0 and HINT in result.output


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
        installer.stage_plan(candidate, before, {'example': '1.0'}, tmp_path)


def test_download_hash_and_locked_plan(tmp_path, monkeypatch):
    class Response(io.BytesIO):
        def geturl(self):
            return 'https://files.pythonhosted.org/packages/example-1.0-py3-none-any.whl'
    monkeypatch.setattr(installer, 'urlopen', lambda *a, **k: Response(b'wheel'))
    lines = installer.stage_plan(report(), {'example': ('1.0', ('local-only>=1',))},
                                 {'example': '1.0'}, tmp_path)
    assert len(lines) == 1 and '--hash=sha256:' in lines[0]
    assert (tmp_path / 'example-1.0-py3-none-any.whl').read_bytes() == b'wheel'
    bad = report()
    bad['install'][0]['download_info']['archive_info']['hashes']['sha256'] = '0' * 64
    other = tmp_path / 'other'
    other.mkdir()
    with pytest.raises(ValueError, match='checksum'):
        installer.stage_plan(bad, {}, {'example': '1.0'}, other)


@pytest.mark.parametrize('url', ['https://evil.test/a.whl', 'file:///a.whl',
                               'https://files.pythonhosted.org/a.tar.gz'])
def test_wrong_source_or_not_wheel(tmp_path, url):
    candidate = report()
    candidate['install'][0]['download_info']['url'] = url
    with pytest.raises(ValueError):
        installer.stage_plan(candidate, {}, {'example': '1.0'}, tmp_path)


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
    result = CliRunner().invoke(main, ['install', 'example=1.0'])
    assert result.exit_code == 0, result.output
    assert len(calls) == 3


def test_version_option_is_gone_and_existing_commands():
    runner = CliRunner()
    result = runner.invoke(main, ['install', 'example', '--version', '1.0'])
    assert result.exit_code == 2 and '--version was removed.' in result.output
    assert HINT in result.output and 'No such option' not in result.output
    assert runner.invoke(main, ['install']).exit_code != 0
    assert runner.invoke(main, ['plugins', 'install', '--help']).exit_code == 0
    assert '--version' in runner.invoke(main, ['plugins', 'install', '--help']).output
    help_text = runner.invoke(main, ['install', '--help']).output
    assert '--version' not in help_text and HINT in help_text


def test_pip_is_current_interpreter_and_no_configuration(monkeypatch):
    def run(args, **kwargs):
        assert args[:4] == [installer.sys.executable, '-I', '-m', 'pip']
        assert kwargs['env']['PIP_CONFIG_FILE'] == installer.os.devnull
        assert 'PIP_EXTRA_INDEX_URL' not in kwargs['env']
        return type('Result', (), {'returncode': 0})()
    monkeypatch.setenv('PIP_EXTRA_INDEX_URL', 'https://not-pypi.invalid')
    monkeypatch.setattr(installer.subprocess, 'run', run)
    installer.pip(['--version'])


def test_missing_pip_fails_with_one_line_before_any_change(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    calls = []
    def no_pip(args, **kwargs):
        calls.append(args)
        return type('Result', (), {'returncode': 1, 'stderr': 'No module named pip\n'})()
    monkeypatch.setattr(installer.subprocess, 'run', no_pip)
    result = CliRunner().invoke(main, ['install', 'example=1.0'])
    assert result.exit_code == 1
    assert result.output.splitlines() == [
        f'Error: livingproof install needs pip, which is not available for '
        f'{installer.sys.executable}. Install pip into this virtualenv, then retry.']
    assert calls == [[installer.sys.executable, '-I', '-m', 'pip', '--version']]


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
    result = CliRunner().invoke(main, ['install', 'example=1.0'])
    assert result.exit_code == 1 and 'changed during preflight' in result.output


def test_unchanged_installed_version_is_not_provenance(tmp_path):
    with pytest.raises(ValueError, match='exact requested'):
        installer.stage_plan({'version': '1', 'install': []},
                             {'example': ('1.0', ())}, {'example': '1'}, tmp_path)


class Pypi:
    """Fake pip: a package index plus the dry-run reports pip would write."""

    def __init__(self, index, before):
        self.index = index  # {name: {version: requires_dist}}
        self.before = before
        self.calls = []
        self.constraints = []

    def item(self, name, version):
        return report(name, version, self.index[name][version])['install'][0]

    def __call__(self, args):
        self.calls.append(args)
        if '--dry-run' not in args:
            return
        if '--no-deps' in args:
            selected = []
            for text in args[args.index('--index-url') + 2:]:
                name, _, version = text.partition('==')
                version = version or max(self.index[name], key=installer.Version)
                selected.append(self.item(name, version))
        else:
            selected = []
            for text in Path(args[args.index('-r') + 1]).read_text().split():
                if text.startswith('https://'):
                    stem = text.rsplit('/', 1)[-1].removesuffix('-py3-none-any.whl')
                    name, version = stem.split('-')
                    selected.append(self.item(name, version))
                    continue
                requirement = installer.Requirement(text)
                self.constraints = Path(args[args.index('-c') + 1]).read_text().split()
                name = requirement.name
                if not any(i['metadata']['name'] == name for i in selected):
                    version = max((v for v in self.index[name]
                                   if requirement.specifier.contains(v)), key=installer.Version,
                                  default=None)
                    if version is None:
                        raise ValueError('pip refused the operation: no match')
                    selected.append(self.item(name, version))
        Path(args[args.index('--report') + 1]).write_text(
            json.dumps({'version': '1', 'install': selected}))


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')

    class Response(io.BytesIO):
        def geturl(self):
            return 'https://files.pythonhosted.org/packages/x.whl'
    monkeypatch.setattr(installer, 'urlopen', lambda *a, **k: Response(b'wheel'))

    def build(index, before):
        fake = Pypi(index, before)
        monkeypatch.setattr(installer, 'snapshot', lambda: before)
        monkeypatch.setattr(installer, 'pip', fake)
        return fake
    return build


def applied(fake):
    locked = fake.calls[-1]
    assert '--require-hashes' in locked
    return locked


def test_single_spec_installs_exact_version(environment):
    fake = environment({'example': {'1.0': (), '2.0': ()}}, {})
    result = CliRunner().invoke(main, ['install', 'example=1.0'])
    assert result.exit_code == 0, result.output
    assert 'Installed example=1.0' in result.output and 'example=2.0' not in result.output
    assert len(fake.calls) == 3


def test_several_specs_install_in_one_plan(environment):
    fake = environment({'a': {'1.0': ()}, 'b': {'2.0': ()}}, {})
    result = CliRunner().invoke(main, ['install', 'a=1.0', 'b=2.0'])
    assert result.exit_code == 0, result.output
    assert 'Installed a=1.0' in result.output and 'Installed b=2.0' in result.output
    assert len(fake.calls) == 3  # one target resolution, one plan, one apply


def test_bare_name_resolves_and_records_the_latest(environment):
    environment({'example': {'1.0': (), '2.0': (), '10.0': ()}}, {})
    result = CliRunner().invoke(main, ['install', 'example', '--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {'installed': [{'name': 'example', 'version': '10.0'}]}


def test_downgrade_installs_the_older_exact_version(environment):
    environment({'example': {'1.0': (), '2.0': ()}}, {'example': ('2.0', ())})
    result = CliRunner().invoke(main, ['install', 'example=1.0', '--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)['installed'] == [{'name': 'example', 'version': '1.0'}]


def test_specs_that_only_fit_together_install_as_one_plan(environment):
    # The installed b=1.0 would block a=2.0 alone; naming both lets the plan fit.
    before = {'a': ('1.0', ()), 'b': ('1.0', ())}
    fake = environment({'a': {'1.0': (), '2.0': ('b>=2',)}, 'b': {'1.0': (), '2.0': ()}}, before)
    alone = CliRunner().invoke(main, ['install', 'a=2.0'])
    assert alone.exit_code == 1
    result = CliRunner().invoke(main, ['install', 'a=2.0', 'b=2.0', '--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)['installed'] == [{'name': 'a', 'version': '2.0'},
                                                       {'name': 'b', 'version': '2.0'}]
    # Neither named package is held at its installed version while planning.
    assert fake.constraints == []


def test_plan_that_changes_an_unnamed_package_is_refused(environment):
    before = {'a': ('1.0', ()), 'b': ('1.0', ())}
    fake = environment({'a': {'2.0': ('b>=2',)}, 'b': {'1.0': (), '2.0': ()}}, before)
    result = CliRunner().invoke(main, ['install', 'a=2.0'])
    assert result.exit_code == 1
    assert 'Plan would change b 1.0 -> 2.0, which was not named' in result.output
    assert not any('--require-hashes' in call for call in fake.calls)


def test_stage_plan_refuses_unnamed_change_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, 'urlopen', lambda *a, **k: pytest.fail('download'))
    plan = report()
    plan['install'] += report('retained', '3')['install']
    with pytest.raises(ValueError, match='would change retained 2 -> 3, which was not named'):
        installer.stage_plan(plan, {'retained': ('2', ())}, {'example': '1.0'}, tmp_path)
