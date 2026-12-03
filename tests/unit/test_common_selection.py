# SPDX-License-Identifier: Apache-2.0
"""One project source and generated lock own wheel and Debian release selection."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tomllib

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fetch_common', ROOT / 'tools/fetch_common.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_current_selection_matches_project_and_lock():
    chosen = module.selection()
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    runtime, = [r for value in project['project']['dependencies']
                if (r := Requirement(value)).name == 'livingproof-common']
    build, = [r for value in project['build-system']['requires']
              if (r := Requirement(value)).name == 'livingproof-common']
    specifier, = runtime.specifier
    assert specifier.operator == '>='
    assert build == runtime
    assert chosen['version'] in runtime.specifier
    assert 'livingproof-common' not in project.get('tool', {}).get('uv', {}).get('sources', {})
    assert chosen['wheel_url'].startswith('https://files.pythonhosted.org/')
    task = (ROOT / 'Taskfile.yml').read_text()
    assert 'tools/fetch_common.py --build' in task
    assert 'uv build --build-constraints dist/common-build-constraints.txt' in task
    rules = json.loads((ROOT / 'renovate.json').read_text())['packageRules']
    assert any(rule['matchManagers'] == ['pep621']
               and rule['matchPackageNames'] == ['livingproof-common']
               and rule['rangeStrategy'] == 'bump' for rule in rules)

@pytest.fixture
def upstream(tmp_path, monkeypatch):
    wheel, deb = b'original wheel', b'original deb'
    def checksum(content):
        return hashlib.sha256(content).hexdigest()
    version = '7.8.9'  # Different release proves no caller-specific version edits.
    base = f'https://github.com/{module.REPOSITORY}/releases/download/v{version}/'
    name = f'livingproof_common-{version}-py3-none-any.whl'
    debname = f'python3-livingproof-common_{version}_all.deb'
    url = f"https://files.pythonhosted.org/packages/example/{name}"
    (tmp_path / 'pyproject.toml').write_text('[tool.uv.sources]\n')
    (tmp_path / 'uv.lock').write_text(
        f'[[package]]\nname = "livingproof-common"\nversion = "{version}"\n'
        'source = {registry = "https://pypi.org/simple"}\n'
        f'wheels = [{{url = "{url}", hash = "sha256:{checksum(wheel)}"}}]\n'
    )
    sums = f'{checksum(wheel)}  {name}\n{checksum(deb)}  {debname}\n'.encode()
    bodies = {name: wheel, debname: deb, 'SHA256SUMS': sums}
    release = {'tag_name': 'v'+version, 'immutable': True, 'draft': False, 'prerelease': False,
               'assets': [{'name': n, 'digest': 'sha256:'+checksum(b), 'browser_download_url': base+n}
                          for n, b in bodies.items()]}
    def read(u):
        if '/releases/tags/' in u:
            return json.dumps(release).encode()
        if u == url:
            return bodies[name]
        assert u != base + name, 'Python wheel must not be fetched from GitHub'
        return bodies[u.removeprefix(base)]

    monkeypatch.setattr(module, 'read', read)
    return tmp_path, bodies, release, name, debname


def test_stages_exact_original_pair_from_lock(upstream):
    root, bodies, _, wheel, deb = upstream
    target = root / 'dist'
    module.fetch(target, root, artifacts=('wheel', 'deb'))
    assert {p.name: p.read_bytes() for p in target.iterdir()} == {n: bodies[n] for n in (wheel, deb)}


@pytest.mark.parametrize('damage', ['mutable', 'wrong_tag', 'wheel', 'deb', 'checksums', 'missing_deb', 'source_drift'])
def test_refuses_before_writing_any_assets(upstream, damage):
    root, bodies, release, wheel, deb = upstream
    if damage == 'mutable':
        release['immutable'] = False
    elif damage == 'wrong_tag':
        release['tag_name'] = 'v9.9.9'
    elif damage in ('wheel', 'deb', 'checksums'):
        bodies[{'wheel': wheel, 'deb': deb, 'checksums': 'SHA256SUMS'}[damage]] = b'tampered'
    elif damage == 'missing_deb':
        release['assets'] = [a for a in release['assets'] if a['name'] != deb]
    else:
        p = root / 'pyproject.toml'
        p.write_text(p.read_text() + 'livingproof-common = {url = "https://example.com/wheel"}\n')
    with pytest.raises(ValueError):
        module.fetch(root / 'dist', root, artifacts=('wheel', 'deb'))
    assert not (root / 'dist').exists()


def test_metadata_reuses_scoped_release_request_without_authenticating_assets(monkeypatch):
    from io import BytesIO
    from livingproof import plugin_management
    api_calls, asset_calls = [], []
    monkeypatch.setenv('LIVINGPROOF_GITHUB_TOKEN', 'test-only-token')
    monkeypatch.setattr(plugin_management, 'request', lambda url: api_calls.append(url) or b'metadata')
    monkeypatch.setattr(module, 'urlopen', lambda url, **kw: asset_calls.append(url) or BytesIO(b'asset'))
    chosen = module.selection()
    api = f"https://api.github.com/repos/{module.REPOSITORY}/releases/tags/v{chosen['version']}"
    assert module.read(api) == b'metadata'
    asset = chosen['wheel_url']
    assert module.read(asset) == b'asset'
    assert api_calls == [api]
    assert asset_calls == [asset]  # plain URL, no Authorization-bearing Request


def test_packaging_token_is_step_local_and_forwarded_only_to_running_container():
    import yaml
    workflow = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())
    assert 'LIVINGPROOF_GITHUB_TOKEN' not in workflow.get('env', {})
    job = workflow['jobs']['build']
    assert 'LIVINGPROOF_GITHUB_TOKEN' not in job.get('env', {})
    steps = [s for s in job['steps'] if 'LIVINGPROOF_GITHUB_TOKEN' in s.get('env', {})]
    step, = steps
    assert step['env']['LIVINGPROOF_GITHUB_TOKEN'] == '${{ github.token }}'
    assert step['run'] == 'task dev:package'
    commands = yaml.safe_load((ROOT / 'Taskfile.yml').read_text())['tasks']['dev:package']['cmds']
    build, package = commands
    assert 'TOKEN' not in build
    assert 'docker compose run --pull never' in package
    assert '-e LIVINGPROOF_GITHUB_TOKEN packaging' in package
    assert '--build-arg' not in package


def test_read_only_packaging_and_separate_failure_reporting():
    import yaml
    jobs = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']
    build, report = jobs['build'], jobs['package-report']
    assert build['permissions'] == {'contents': 'read'}
    assert not any(s.get('uses') == './.github/actions/test-results' for s in build['steps'])
    gate, = [s for s in build['steps'] if '--publish-check false' in s.get('run', '')]
    assert gate['if'] == '${{ !cancelled() }}'
    upload, = [s for s in build['steps'] if s.get('with', {}).get('name', '').startswith('package-report-input-')]
    assert upload['if'] == '${{ !cancelled() }}'
    assert upload['with']['if-no-files-found'] == 'error'
    assert report['permissions'] == {'contents': 'read', 'checks': 'write'}
    assert report['needs'] == 'build'
    assert report['if'] == '${{ !cancelled() }}'  # reports survive build failure
    assert report['strategy']['matrix']['architecture'] == ['amd64', 'arm64']
    download = report['steps'][1]
    assert download['with']['name'] == upload['with']['name']
    assert download['continue-on-error'] is True  # missing input reaches strict JUnit gate
    publisher = report['steps'][2]
    assert publisher['uses'] == './.github/actions/test-results'
    assert publisher['if'] == '${{ !cancelled() }}'
    assert publisher['with']['path'] == upload['with']['path']
    assert jobs['consume']['needs'] == ['build', 'package-report']
    assert all('docker' not in s.get('run', '') and 'task setup' not in s.get('run', '')
               for s in report['steps'])


def test_normal_build_fetches_only_the_wheel(upstream, monkeypatch):
    root, bodies, _, wheel, _ = upstream
    original = module.read
    requested = []
    monkeypatch.setattr(module, 'read', lambda url: requested.append(url) or original(url))
    module.fetch(root / 'dist', root)
    assert {p.name for p in (root / 'dist').iterdir()} == {wheel}
    assert requested == [module.selection(root)['wheel_url']]
    assert (root / 'dist' / wheel).read_bytes() == bodies[wheel]


def test_debian_consumer_fetches_only_verified_upstream_deb(upstream, monkeypatch):
    root, bodies, _, _, deb = upstream
    original = module.read
    requested = []
    monkeypatch.setattr(module, 'read', lambda url: requested.append(url) or original(url))
    module.fetch(root / 'dist', root, artifacts=('deb',))
    chosen = module.selection(root)
    assert requested == [
        f"https://api.github.com/repos/{module.REPOSITORY}/releases/tags/v{chosen['version']}",
        chosen['base'] + 'SHA256SUMS',
        chosen['base'] + deb,
    ]
    assert {p.name for p in (root / 'dist').iterdir()} == {deb}
    assert (root / 'dist' / deb).read_bytes() == bodies[deb]



def test_build_uses_the_exact_staged_common_wheel(upstream):
    root, bodies, _, wheel, _ = upstream
    target = root / 'dist'
    module.stage_build(target, root)
    assert (target / wheel).read_bytes() == bodies[wheel]
    assert (target / 'common-build-constraints.txt').read_text() == (
        f'livingproof-common @ {(target / wheel).as_uri()}\n'
    )


@pytest.mark.parametrize('replacement', [
    ('https://pypi.org/simple', 'https://example.com/simple'),
    ('files.pythonhosted.org', 'example.com'),
    ('https://files.pythonhosted.org', 'http://files.pythonhosted.org'),
    ('livingproof_common-7.8.9', 'livingproof_common-7.8.10'),
    ('sha256:', 'sha512:'),
])
def test_registry_lock_identity_mismatch_fails_closed(upstream, replacement):
    root, *_ = upstream
    lock = root / 'uv.lock'
    lock.write_text(lock.read_text().replace(*replacement))
    with pytest.raises(ValueError, match='wheel locked from public PyPI'):
        module.selection(root)
