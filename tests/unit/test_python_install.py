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
    assert json.loads(result.output) == {
        'installed': [{
            'name': 'example',
            'version': '10.0',
            'wheel': 'example-10.0-py3-none-any.whl',
            'sha256': hashlib.sha256(b'wheel').hexdigest(),
        }]
    }


def test_downgrade_installs_the_older_exact_version(environment):
    environment({'example': {'1.0': (), '2.0': ()}}, {'example': ('2.0', ())})
    result = CliRunner().invoke(main, ['install', 'example=1.0', '--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)['installed'] == [{
        'name': 'example',
        'version': '1.0',
        'wheel': 'example-1.0-py3-none-any.whl',
        'sha256': hashlib.sha256(b'wheel').hexdigest(),
    }]


def test_specs_that_only_fit_together_install_as_one_plan(environment):
    # The installed b=1.0 would block a=2.0 alone; naming both lets the plan fit.
    before = {'a': ('1.0', ()), 'b': ('1.0', ())}
    fake = environment({'a': {'1.0': (), '2.0': ('b>=2',)}, 'b': {'1.0': (), '2.0': ()}}, before)
    alone = CliRunner().invoke(main, ['install', 'a=2.0'])
    assert alone.exit_code == 1
    result = CliRunner().invoke(main, ['install', 'a=2.0', 'b=2.0', '--json'])
    assert result.exit_code == 0, result.output
    expected_digest = hashlib.sha256(b'wheel').hexdigest()
    assert json.loads(result.output)['installed'] == [
        {'name': 'a', 'version': '2.0', 'wheel': 'a-2.0-py3-none-any.whl',
         'sha256': expected_digest},
        {'name': 'b', 'version': '2.0', 'wheel': 'b-2.0-py3-none-any.whl',
         'sha256': expected_digest},
    ]
    # Neither named package is held at its installed version while planning.
    assert fake.constraints == []


def test_json_records_distinct_verified_wheel_digests_and_transitive_deps(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')

    wheels = {
        'a-2.0-py3-none-any.whl': b'wheel-a-bytes',
        'dep-1.5-py3-none-any.whl': b'wheel-dep-bytes',
    }
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in wheels.items()}

    class Response(io.BytesIO):
        def __init__(self, url, data):
            super().__init__(data)
            self._url = url

        def geturl(self):
            return self._url

    monkeypatch.setattr(
        installer, 'urlopen', lambda url, timeout=60: Response(url, wheels[url.rsplit('/', 1)[-1]])
    )

    def make_item(name, version, requires=()):
        filename = f'{name}-{version}-py3-none-any.whl'
        return {
            'metadata': {'name': name, 'version': version, 'requires_dist': list(requires)},
            'download_info': {
                'url': f'https://files.pythonhosted.org/packages/{filename}',
                'archive_info': {'hashes': {'sha256': digests[filename]}},
            },
        }

    def fake_pip(args):
        if '--dry-run' not in args:
            return
        if '--no-deps' in args:
            selected = [make_item('a', '2.0', ('dep>=1.0',))]
        else:
            selected = [make_item('a', '2.0', ('dep>=1.0',)), make_item('dep', '1.5')]
        Path(args[args.index('--report') + 1]).write_text(
            json.dumps({'version': '1', 'install': selected})
        )

    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    monkeypatch.setattr(installer, 'pip', fake_pip)
    result = CliRunner().invoke(main, ['install', 'a=2.0', '--json'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        'installed': [
            {
                'name': 'a',
                'version': '2.0',
                'wheel': 'a-2.0-py3-none-any.whl',
                'sha256': digests['a-2.0-py3-none-any.whl'],
            },
            {
                'name': 'dep',
                'version': '1.5',
                'wheel': 'dep-1.5-py3-none-any.whl',
                'sha256': digests['dep-1.5-py3-none-any.whl'],
            },
        ]
    }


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


def _make_wheel(
    directory: Path,
    name: str,
    version: str,
    *,
    requires: tuple[str, ...] = (),
    tag: str = 'py3-none-any',
    meta_name: str | None = None,
    meta_version: str | None = None,
    requires_python: str | None = None,
    files: dict[str, str] | None = None,
) -> tuple[Path, str]:
    import zipfile

    dist_name = name.replace('-', '_')
    wheel_path = directory / f'{dist_name}-{version}-{tag}.whl'
    lines = [
        'Metadata-Version: 2.1',
        f'Name: {meta_name or name}',
        f'Version: {meta_version or version}',
        *([f'Requires-Python: {requires_python}'] if requires_python else []),
        *(f'Requires-Dist: {req}' for req in requires),
    ]
    dist_info = f'{dist_name}-{version}.dist-info'
    with zipfile.ZipFile(wheel_path, 'w') as archive:
        archive.writestr(f'{dist_info}/METADATA', '\n'.join(lines) + '\n')
        archive.writestr(f'{dist_info}/WHEEL', 'Wheel-Version: 1.0\n')
        archive.writestr(f'{dist_info}/RECORD', '')
        for member, text in (files or {}).items():
            archive.writestr(member, text)
    digest = hashlib.sha256(wheel_path.read_bytes()).hexdigest()
    return wheel_path, digest


def _write_sums(directory: Path, entries: list[tuple[Path, str]]) -> Path:
    sums = directory / 'SHA256SUMS'
    sums.write_text(''.join(f'{digest}  {path.name}\n' for path, digest in entries))
    return sums


def test_artifact_cli_validation_rejects_bad_combinations(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    whl, digest = _make_wheel(tmp_path, 'example', '1.0')
    sums = _write_sums(tmp_path, [(whl, digest)])

    for args, message in (
        (['install'], 'Name at least one package or pass --artifact'),
        (['install', '--artifact', str(whl)], '--artifact requires --checksums'),
        (['install', '--checksums', str(sums)], '--checksums requires --artifact'),
        (['install', '--artifact', str(whl), '--checksums', str(sums), 'example=1.0'],
         'Do not mix package specs with --artifact'),
    ):
        result = CliRunner().invoke(main, args)
        assert result.exit_code == 2 and message in result.output, (args, result.output)


def test_artifact_rejects_non_wheel_incompatible_tag_duplicate_and_bad_checksums(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    monkeypatch.setattr(installer, '_require_venv', lambda: None)

    tarball = tmp_path / 'example-1.0.tar.gz'
    tarball.write_bytes(b'not-a-wheel')
    sums = _write_sums(tmp_path, [(tarball, hashlib.sha256(b'not-a-wheel').hexdigest())])
    with pytest.raises(ValueError, match='only local .whl files are supported'):
        installer.install_artifacts([tarball], sums)

    bad_tag, bad_digest = _make_wheel(tmp_path, 'example', '1.0', tag='cp399-cp399-win_amd64')
    sums_bad_tag = _write_sums(tmp_path, [(bad_tag, bad_digest)])
    with pytest.raises(ValueError, match='not compatible with this Python interpreter'):
        installer.install_artifacts([bad_tag], sums_bad_tag)

    whl1, d1 = _make_wheel(tmp_path, 'example', '1.0')
    whl2, d2 = _make_wheel(tmp_path, 'Example_Pkg', '2.0', meta_name='example')
    sums_dup = _write_sums(tmp_path, [(whl1, d1), (whl2, d2)])
    with pytest.raises(ValueError, match='differs from filename'):
        installer.install_artifacts([whl2], sums_dup)

    d_other = tmp_path / 'other'
    d_other.mkdir()
    whl_dup, d_dup = _make_wheel(d_other, 'example', '2.0')
    sums_both = _write_sums(tmp_path, [(whl1, d1), (whl_dup, d_dup)])
    with pytest.raises(ValueError, match='named more than once'):
        installer.install_artifacts([whl1, whl_dup], sums_both)

    sums_missing = _write_sums(tmp_path, [(whl_dup, d_dup)])
    with pytest.raises(ValueError, match='No SHA-256 checksum'):
        installer.install_artifacts([whl1], sums_missing)

    sums_mismatch = _write_sums(tmp_path, [(whl1, '0' * 64)])
    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    with pytest.raises(ValueError, match='checksum mismatch'):
        installer.install_artifacts([whl1], sums_mismatch)


def test_artifact_install_checks_dependencies_and_installs_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    calls = []
    monkeypatch.setattr(installer, 'pip', lambda args: calls.append(args))

    # Same-version replacement succeeds with --no-index --no-deps --require-hashes.
    whl, digest = _make_wheel(tmp_path, 'example', '1.0', requires=('dep>=1.0',))
    sums = _write_sums(tmp_path, [(whl, digest)])
    monkeypatch.setattr(installer, 'snapshot', lambda: {'example': ('1.0', ()), 'dep': ('1.2', ())})

    result = CliRunner().invoke(
        main, ['install', '--artifact', str(whl), '--checksums', str(sums), '--json']
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)['installed'] == [{
        'name': 'example',
        'version': '1.0',
        'wheel': whl.name,
        'sha256': digest,
    }]
    assert len(calls) == 1
    assert '--no-index' in calls[0] and '--no-deps' in calls[0] and '--require-hashes' in calls[0]


def test_artifact_install_dependency_conflicts_and_mutual_satisfaction(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run on conflict'))

    # Missing dependency reports package, required range, and absence.
    whl_missing, d_missing = _make_wheel(tmp_path, 'a', '2.0', requires=('missing>=1.0',))
    sums_missing = _write_sums(tmp_path, [(whl_missing, d_missing)])
    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    with pytest.raises(ValueError, match='requires missing>=1.0, but missing is not installed'):
        installer.install_artifacts([whl_missing], sums_missing)

    # Incompatible installed version reports installed version.
    whl_old, d_old = _make_wheel(tmp_path, 'a', '2.0', requires=('b>=2.0',))
    sums_old = _write_sums(tmp_path, [(whl_old, d_old)])
    monkeypatch.setattr(installer, 'snapshot', lambda: {'b': ('1.0', ())})
    with pytest.raises(ValueError, match='requires b>=2.0, but b==1.0 is installed'):
        installer.install_artifacts([whl_old], sums_old)

    # Retained package rejecting candidate version fails before pip.
    whl_cand, d_cand = _make_wheel(tmp_path, 'candidate', '2.0')
    sums_cand = _write_sums(tmp_path, [(whl_cand, d_cand)])
    monkeypatch.setattr(
        installer, 'snapshot', lambda: {'retained': ('1.0', ('candidate<2',)), 'candidate': ('1.0', ())}
    )
    with pytest.raises(
        ValueError, match='Plan conflicts with retained: requires candidate<2, but candidate==2.0'
    ):
        installer.install_artifacts([whl_cand], sums_cand)

    # Two explicitly supplied wheels satisfying each other's requirements succeed together.
    calls = []
    monkeypatch.setattr(installer, 'pip', lambda args: calls.append(args))
    d_pair = tmp_path / 'pair'
    d_pair.mkdir()
    whl_a, da = _make_wheel(d_pair, 'a', '2.0', requires=('b>=2.0',))
    whl_b, db = _make_wheel(d_pair, 'b', '2.0', requires=('a>=2.0',))
    sums_pair = _write_sums(d_pair, [(whl_a, da), (whl_b, db)])
    monkeypatch.setattr(installer, 'snapshot', lambda: {'a': ('1.0', ()), 'b': ('1.0', ())})
    result = CliRunner().invoke(
        main,
        [
            'install',
            '--artifact',
            str(whl_a),
            '--artifact',
            str(whl_b),
            '--checksums',
            str(sums_pair),
            '--json',
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        'installed': [
            {'name': 'a', 'version': '2.0', 'wheel': whl_a.name, 'sha256': da},
            {'name': 'b', 'version': '2.0', 'wheel': whl_b.name, 'sha256': db},
        ]
    }
    assert len(calls) == 1


def test_artifact_rejects_metadata_version_and_python_requirement_before_pip(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))

    skewed, d_skewed = _make_wheel(tmp_path, 'example', '1.0', meta_version='1.1')
    sums = _write_sums(tmp_path, [(skewed, d_skewed)])
    with pytest.raises(ValueError, match='differs from filename'):
        installer.install_artifacts([skewed], sums)

    # A wheel whose Requires-Python excludes this interpreter fails before pip runs.
    future, d_future = _make_wheel(tmp_path, 'future', '1.0', requires_python='>=99')
    sums = _write_sums(tmp_path, [(future, d_future)])
    with pytest.raises(ValueError, match=r'future-1.0-py3-none-any.whl requires Python >=99'):
        installer.install_artifacts([future], sums)


def test_artifact_metadata_comes_from_the_verified_staged_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    monkeypatch.setattr(installer, 'snapshot', lambda: {})
    monkeypatch.setattr(installer, 'pip', lambda _: None)
    whl, digest = _make_wheel(tmp_path, 'example', '1.0')
    sums = _write_sums(tmp_path, [(whl, digest)])

    inspected = []
    real = installer._read_wheel_metadata

    def spy(path):
        inspected.append((path, hashlib.sha256(path.read_bytes()).hexdigest()))
        return real(path)

    monkeypatch.setattr(installer, '_read_wheel_metadata', spy)
    installer.install_artifacts([whl], sums)
    # Metadata is read from a private copy whose bytes match the checksum, never the
    # caller's path, so it cannot be swapped between verification and inspection.
    assert [(path.parent != whl.parent, found) for path, found in inspected] == [(True, digest)]


def test_checksum_file_parsing(tmp_path):
    good = hashlib.sha256(b'a').hexdigest()
    sums = tmp_path / 'SHA256SUMS'
    sums.write_text(f'{good.upper()}  one.whl\n\n{good} *dist/two.whl\n{good}  one.whl\n')
    assert installer.parse_checksums(sums) == {'one.whl': good, 'two.whl': good}

    for text, message in (
        ('', 'No checksums found'),
        ('not-a-digest  one.whl\n', 'Malformed SHA256SUMS entry'),
        (f'{good}  one.whl\n{"1" * 64}  one.whl\n', 'Conflicting checksums for one.whl'),
    ):
        sums.write_text(text)
        with pytest.raises(ValueError, match=message):
            installer.parse_checksums(sums)


def test_artifact_install_with_real_pip_offline_replaces_same_version(tmp_path, monkeypatch):
    """Real pip in a throwaway venv: same-version replacement, hashes, no network."""
    import subprocess
    import sys

    venv = tmp_path / 'venv'
    try:
        subprocess.run([sys.executable, '-m', 'venv', str(venv)], check=True,
                       capture_output=True)
    except subprocess.CalledProcessError:
        pytest.skip('venv with ensurepip is unavailable')
    python = venv / 'bin' / 'python'

    def run(code):
        return subprocess.run([str(python), '-c', code], check=True, capture_output=True,
                              text=True).stdout.strip()

    bundled_dir, candidate_dir = tmp_path / 'bundled', tmp_path / 'candidate'
    bundled_dir.mkdir()
    candidate_dir.mkdir()
    bundled, bundled_digest = _make_wheel(bundled_dir, 'example', '1.0',
                                          files={'example.py': "ORIGIN = 'bundled'\n"})
    candidate, candidate_digest = _make_wheel(candidate_dir, 'example', '1.0',
                                              files={'example.py': "ORIGIN = 'candidate'\n"})
    retained, retained_digest = _make_wheel(bundled_dir, 'retained', '3.0',
                                            files={'retained.py': 'X = 1\n'})
    subprocess.run([str(python), '-m', 'pip', 'install', '--no-index', '--no-deps',
                    str(bundled), str(retained)], check=True, capture_output=True)
    assert run('import example; print(example.ORIGIN)') == 'bundled'

    def installed_state():
        return run('from importlib.metadata import distributions as d;'
                   'print(sorted((x.metadata["Name"], x.version) for x in d()'
                   ' if x.metadata["Name"] in ("example", "retained")))')

    before = installed_state()
    # Run the installer against the throwaway venv, with any network access refused.
    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    monkeypatch.setattr(installer.sys, 'executable', str(python))
    monkeypatch.setattr(installer, 'snapshot', lambda: {'example': ('1.0', ()),
                                                       'retained': ('3.0', ())})
    for proxy in ('https_proxy', 'HTTPS_PROXY', 'http_proxy', 'HTTP_PROXY'):
        monkeypatch.setenv(proxy, 'http://127.0.0.1:9')
    sums = _write_sums(candidate_dir, [(candidate, candidate_digest)])

    wrong = _write_sums(tmp_path, [(candidate, '0' * 64)])
    with pytest.raises(ValueError, match='checksum mismatch'):
        installer.install_artifacts([candidate], wrong)
    assert run('import example; print(example.ORIGIN)') == 'bundled'

    result = CliRunner().invoke(
        main, ['install', '--artifact', str(candidate), '--checksums', str(sums), '--json']
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        'installed': [{
            'name': 'example',
            'version': '1.0',
            'wheel': candidate.name,
            'sha256': candidate_digest,
        }]
    }
    assert run('import example; print(example.ORIGIN)') == 'candidate'
    assert installed_state() == before


def test_artifact_install_refuses_a_changing_or_unsuitable_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    whl, digest = _make_wheel(tmp_path, 'example', '1.0')
    sums = _write_sums(tmp_path, [(whl, digest)])

    def not_a_venv():
        raise ValueError('Use a dedicated virtualenv')

    monkeypatch.setattr(installer, '_require_venv', not_a_venv)
    with pytest.raises(ValueError, match='dedicated virtualenv'):
        installer.install_artifacts([whl], sums)

    monkeypatch.setattr(installer, '_require_venv', lambda: None)
    states = iter([{}, {'other': ('1', ())}])
    monkeypatch.setattr(installer, 'snapshot', lambda: next(states))
    with pytest.raises(ValueError, match='environment changed during preflight'):
        installer.install_artifacts([whl], sums)


def test_json_emits_no_stdout_on_checksum_failure_or_unverified_stage(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.sys, 'prefix', str(tmp_path))
    monkeypatch.setattr(installer.site, 'ENABLE_USER_SITE', False)
    (tmp_path / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
    monkeypatch.setattr(installer, 'snapshot', lambda: {})

    whl, _digest = _make_wheel(tmp_path, 'example', '1.0')
    wrong_sums = _write_sums(tmp_path, [(whl, '0' * 64)])
    monkeypatch.setattr(installer, 'pip', lambda _: pytest.fail('pip must not run'))
    artifact_fail = CliRunner().invoke(
        main, ['install', '--artifact', str(whl), '--checksums', str(wrong_sums), '--json']
    )
    assert artifact_fail.exit_code == 1
    assert '"installed"' not in artifact_fail.stdout
    assert 'checksum mismatch' in artifact_fail.output

    def planning_only(args):
        if '--dry-run' not in args:
            pytest.fail('pip install must not run when staged provenance mismatches')
        Path(args[args.index('--report') + 1]).write_text(json.dumps(report()))

    monkeypatch.setattr(installer, 'pip', planning_only)
    monkeypatch.setattr(installer, 'stage_plan', lambda *a: ['fixture --hash=sha256:abc\n'])
    pypi_fail = CliRunner().invoke(main, ['install', 'example=1.0', '--json'])
    assert pypi_fail.exit_code == 1
    assert '"installed"' not in pypi_fail.stdout
    assert 'Staged wheel provenance does not match' in pypi_fail.output
