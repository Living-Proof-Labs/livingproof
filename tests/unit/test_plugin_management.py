# SPDX-License-Identifier: Apache-2.0
import hashlib
from io import BytesIO
import json
from types import SimpleNamespace
import socket
from urllib.error import HTTPError, URLError

from click.testing import CliRunner
import pytest

from livingproof.cli import main
from livingproof import plugin_management as pm


def test_management_help_is_offline(monkeypatch):
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    for args in [('plugins', '--help'), ('plugins', 'install', '--help'),
                 ('plugins', 'versions', '--help'), ('--help',)]:
        assert CliRunner().invoke(main, args).exit_code == 0


def test_absent_status_offline(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(pm.metadata, 'distribution', absent)
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    result = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert result.exit_code == 1
    assert 'not installed' in result.output


def published_releases(count):
    """Newest first. The release at index 20 is absent from the default window."""
    return [{'tag_name': f'v{count - index}.0.0', 'name': f'Release {count - index}'}
            for index in range(count)]


def page_body(records, url):
    page = int(url.rsplit('page=', 1)[-1])
    start = (page - 1) * 100
    return BytesIO(json.dumps(records[start:start + 100]).encode())


@pytest.fixture
def release_listing(monkeypatch):
    """Feed versions with more than 20 releases, or an absent, empty, or error page."""
    state = {'urls': []}

    def urlopen(request, timeout):
        state['urls'].append(request.full_url)
        return state['handler'](request)

    monkeypatch.setattr(pm, 'urlopen', urlopen)

    def configure(handler):
        state['handler'] = handler
        state['urls'] = []
        return state

    return configure


def test_recent_listing_keeps_only_the_newest_window(release_listing):
    records = published_releases(130)
    state = release_listing(lambda request: page_body(records, request.full_url))
    runner = CliRunner()
    result = runner.invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 0
    lines = result.output.splitlines()
    assert lines == [f'v{number}.0.0\tRelease {number}' for number in range(130, 110, -1)]
    assert 'v110.0.0' not in result.output
    assert [url.rsplit('page=', 1)[-1] for url in state['urls']] == ['1']
    state['urls'].clear()
    wider = runner.invoke(main, ['plugins', 'versions', pm.REPORTER, '--limit', '121'])
    assert wider.exit_code == 0
    wider_lines = wider.output.splitlines()
    assert len(wider_lines) == 121
    assert wider_lines[:20] == lines
    assert wider_lines[20] == 'v110.0.0\tRelease 110'
    assert [url.rsplit('page=', 1)[-1] for url in state['urls']] == ['1', '2']


def test_absent_release_listing(release_listing):
    def handler(request):
        raise HTTPError(request.full_url, 404, 'absent', {}, None)
    release_listing(handler)
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 1
    assert 'not found' in result.output


def test_empty_release_listing(release_listing):
    release_listing(lambda request: BytesIO(b'[]'))
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 0
    assert result.output == ''


@pytest.mark.parametrize('payload,text', [
    (b'not-json', 'invalid release metadata'),
    (b'{"message": "bad"}', 'invalid release-list metadata'),
])
def test_error_release_listing(release_listing, payload, text):
    release_listing(lambda request: BytesIO(payload))
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 1
    assert text in result.output


def test_release_listing_request_error(release_listing):
    def handler(request):
        raise HTTPError(request.full_url, 500, 'down', {}, None)
    release_listing(handler)
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 1
    assert 'HTTP 500' in result.output


def test_unknown_name_rejected_before_network(monkeypatch):
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    for action in ('install', 'versions', 'status'):
        assert CliRunner().invoke(main, ['plugins', action, 'https://evil/test']).exit_code == 2


@pytest.mark.parametrize('error,text', [
    (URLError('offline'), 'offline'),
    (HTTPError('https://api.github.com', 429, 'limited', {}, None), 'rate limit'),
    (HTTPError('https://api.github.com', 404, 'absent', {}, None), 'not found'),
])
def test_network_errors(monkeypatch, error, text):
    def broken(req, timeout):
        raise error
    monkeypatch.setattr(pm, 'urlopen', broken)
    with pytest.raises(Exception, match=text):
        pm.request('https://api.github.com')


def release_transport(monkeypatch, respond):
    """Script the release opener. respond(attempt, request) returns a body or raises."""
    calls = []
    sleeps = []

    def urlopen(request, timeout):
        calls.append(request.full_url)
        return respond(len(calls), request)

    monkeypatch.setattr(pm, 'urlopen', urlopen)
    monkeypatch.setattr(pm, 'pause', sleeps.append)
    return calls, sleeps


@pytest.mark.parametrize('status', [502, 503, 504])
def test_transient_status_then_success(monkeypatch, status):
    def respond(attempt, request):
        if attempt == 1:
            raise HTTPError(request.full_url, status, 'unavailable', {}, None)
        return BytesIO(b'ok')
    calls, sleeps = release_transport(monkeypatch, respond)
    assert pm.request('https://api.github.com/repos/example/releases/tags/v1.6.0') == b'ok'
    assert len(calls) == 2
    assert sleeps == [pm.RELEASE_RETRY_BASE_SECONDS]


def test_repeated_502_fails_after_every_attempt(monkeypatch):
    def respond(attempt, request):
        raise HTTPError(request.full_url, 502, 'bad gateway', {}, None)
    calls, sleeps = release_transport(monkeypatch, respond)
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 1
    assert result.output == (
        'Error: Release request failed (HTTP 502). Retry when the service is available.\n')
    assert len(calls) == pm.RELEASE_ATTEMPTS
    assert len(sleeps) == pm.RELEASE_ATTEMPTS - 1


@pytest.mark.parametrize('error', [
    ConnectionResetError('Connection reset by peer'),
    URLError(ConnectionResetError('Connection reset by peer')),
], ids=['reset', 'wrapped reset'])
def test_connection_reset_is_retried(monkeypatch, error):
    def respond(attempt, request):
        if attempt == 1:
            raise error
        return BytesIO(b'ok')
    calls, sleeps = release_transport(monkeypatch, respond)
    assert pm.request('https://api.github.com/repos/example/releases/tags/v1.6.0') == b'ok'
    assert len(calls) == 2
    assert sleeps == [pm.RELEASE_RETRY_BASE_SECONDS]


@pytest.mark.parametrize('error,text', [
    (HTTPError('https://api.github.com', 404, 'absent', {}, None), 'not found'),
    (HTTPError('https://api.github.com', 403, 'denied', {}, None), 'rate limit'),
    (HTTPError('https://api.github.com', 429, 'limited', {}, None), 'rate limit'),
    (HTTPError('https://api.github.com', 500, 'down', {}, None), 'HTTP 500'),
    (URLError('offline'), 'offline'),
    (URLError(socket.gaierror(socket.EAI_NONAME, 'Name or service not known')), 'offline'),
])
def test_non_transient_release_errors_fail_immediately(monkeypatch, error, text):
    def respond(attempt, request):
        raise error
    calls, sleeps = release_transport(monkeypatch, respond)
    with pytest.raises(Exception, match=text):
        pm.request('https://api.github.com')
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize('error', [
    TimeoutError('timed out'),
    URLError(TimeoutError('timed out')),
    URLError(socket.timeout('timed out')),
], ids=['timeout', 'wrapped timeout', 'wrapped socket.timeout'])
def test_timeout_is_retried(monkeypatch, error):
    def respond(attempt, request):
        if attempt == 1:
            raise error
        return BytesIO(b'ok')
    calls, sleeps = release_transport(monkeypatch, respond)
    assert pm.request('https://api.github.com/repos/example/releases/tags/v1.6.0') == b'ok'
    assert len(calls) == 2
    assert sleeps == [pm.RELEASE_RETRY_BASE_SECONDS]


def test_fourth_attempt_can_succeed(monkeypatch):
    def respond(attempt, request):
        if attempt < pm.RELEASE_ATTEMPTS:
            raise HTTPError(request.full_url, 502, 'bad gateway', {}, None)
        return BytesIO(b'ok')
    calls, sleeps = release_transport(monkeypatch, respond)
    assert pm.request('https://api.github.com/repos/example/releases/tags/v1.6.0') == b'ok'
    assert len(calls) == pm.RELEASE_ATTEMPTS
    assert sleeps == [pm.RELEASE_RETRY_BASE_SECONDS, pm.RELEASE_RETRY_MAX_DELAY_SECONDS,
                      pm.RELEASE_RETRY_MAX_DELAY_SECONDS]


def test_release_backoff_stays_under_the_cap(monkeypatch):
    def respond(attempt, request):
        raise HTTPError(request.full_url, 502, 'bad gateway', {}, None)
    calls, sleeps = release_transport(monkeypatch, respond)
    with pytest.raises(Exception, match='HTTP 502'):
        pm.request('https://api.github.com/repos/example/releases/tags/v1.6.0')
    assert len(calls) == pm.RELEASE_ATTEMPTS
    uncapped = sum(pm.RELEASE_RETRY_BASE_SECONDS * (2 ** index) for index in range(len(sleeps)))
    assert uncapped > pm.RELEASE_RETRY_TOTAL_CAP_SECONDS
    assert sleeps == [pm.RELEASE_RETRY_BASE_SECONDS, pm.RELEASE_RETRY_MAX_DELAY_SECONDS,
                      pm.RELEASE_RETRY_MAX_DELAY_SECONDS]
    assert all(delay <= pm.RELEASE_RETRY_MAX_DELAY_SECONDS for delay in sleeps)
    assert sum(sleeps) < pm.RELEASE_RETRY_TOTAL_CAP_SECONDS


@pytest.mark.parametrize('checksum', ['0' * 64, None])
def test_checksum_failure_no_file(tmp_path, monkeypatch, checksum):
    asset = {'name': 'test.whl', 'browser_download_url':
             f'https://github.com/{pm.REGISTRY[pm.REPORTER]}/releases/download/v1/test.whl'}
    sums = {**asset, 'name': 'SHA256SUMS', 'browser_download_url':
            asset['browser_download_url'].replace('test.whl', 'SHA256SUMS')}
    monkeypatch.setattr(pm, 'request', lambda url: (
        f'{checksum}  test.whl\n'.encode() if url.endswith('SHA256SUMS') else b'wheel'))
    with pytest.raises(Exception, match='Checksum mismatch|SHA256SUMS entry'):
        pm.verified_asset(pm.REPORTER, {'tag_name': 'v1', 'assets': [sums]}, asset, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_asset_registry_boundary():
    with pytest.raises(Exception, match='trusted repository'):
        pm.asset_url(pm.REPORTER, {'name': 'a.whl', 'browser_download_url': 'https://evil/a.whl'})


def test_verified_download(tmp_path, monkeypatch):
    base = f'https://github.com/{pm.REGISTRY[pm.REPORTER]}/releases/download/v1/'
    asset = {'name': 'a.whl', 'browser_download_url': base + 'a.whl'}
    sums = {'name': 'SHA256SUMS', 'browser_download_url': base + 'SHA256SUMS'}
    monkeypatch.setattr(pm, 'request', lambda url: (
        (hashlib.sha256(b'wheel').hexdigest() + '  a.whl').encode()
        if url.endswith('SHA256SUMS') else b'wheel'))
    assert pm.verified_asset(pm.REPORTER, {'assets': [sums]}, asset, tmp_path).read_bytes() == b'wheel'


def test_venv_precedes_dpkg(monkeypatch):
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: object())
    monkeypatch.setattr(pm.sys, 'prefix', '/venv')
    monkeypatch.setattr(pm.sys, 'base_prefix', '/usr')
    monkeypatch.setattr(pm.subprocess, 'run', lambda *args, **kw: pytest.fail('dpkg queried'))
    pm.require_virtualenv()


def test_debian_owned_root_refuses_plugin_install(monkeypatch, tmp_path):
    monkeypatch.setattr(pm.sys, 'prefix', '/usr')
    monkeypatch.setattr(pm.sys, 'base_prefix', '/usr')
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name:
                        SimpleNamespace(locate_file=lambda name: tmp_path / name))
    monkeypatch.setattr(pm.shutil, 'which', lambda name: '/usr/bin/dpkg-query')
    monkeypatch.setattr(pm.subprocess, 'run', lambda args, **kw: SimpleNamespace(
        returncode=0, stdout='install ok installed' if '-W' in args else 'livingproof: /usr/x'))
    monkeypatch.setattr(pm, 'release', lambda *args: pytest.fail('unexpected network'))
    result = CliRunner().invoke(main, ['plugins', 'install', pm.VERIFIER])
    assert result.exit_code == 1
    assert 'No plugin publishes a Debian package' in result.output


def test_broken_status_is_not_success(monkeypatch):
    dist = SimpleNamespace(version='1.6.0', name=pm.REPORTER)
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: dist)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [])
    with pytest.raises(Exception, match='missing or ambiguous'):
        pm.installed(pm.REPORTER)


def test_release_selection(monkeypatch):
    calls = []
    monkeypatch.setattr(pm, 'api', lambda name, suffix:
                        calls.append(suffix) or {'tag_name': 'v1.6.0'})
    pm.release(pm.REPORTER, None)
    pm.release(pm.REPORTER, '1.6.0')
    assert calls == ['/latest', '/tags/v1.6.0']
    with pytest.raises(Exception, match='Version must'):
        pm.release(pm.REPORTER, 'https://evil')


def test_invalid_api_response(monkeypatch):
    monkeypatch.setattr(pm, 'request', lambda url: b'not json')
    with pytest.raises(Exception, match='invalid release metadata'):
        pm.api(pm.REPORTER, '/latest')
    monkeypatch.setattr(pm, 'request', lambda url: json.dumps({}).encode())
    assert pm.api(pm.REPORTER, '/latest') == {}


def test_common_conflict_fails_before_install(monkeypatch, tmp_path):
    monkeypatch.setattr(pm, 'require_virtualenv', lambda: None)
    monkeypatch.setattr(pm, 'release', lambda *args: {'tag_name': 'v1.6.0'})
    monkeypatch.setattr(pm, 'select', lambda *args: {})
    monkeypatch.setattr(pm, 'verified_asset', lambda *args: tmp_path / 'report.whl')
    monkeypatch.setattr(pm, 'inspect', lambda *args: ('1.6.0', '2.0.0'))
    monkeypatch.setattr(pm.metadata, 'requires', lambda name: ['livingproof-common==1.0.0'])
    monkeypatch.setattr(pm.subprocess, 'run', lambda *args, **kw: pytest.fail('mutation'))
    with pytest.raises(Exception, match='incompatible with root'):
        pm.install(pm.REPORTER, '1.6.0')


def test_common_unavailable_fails_before_install(monkeypatch, tmp_path):
    monkeypatch.setattr(pm, 'require_virtualenv', lambda: None)
    def release(name, version):
        if name == pm.COMMON:
            pm.fail('Common release not found')
        return {'tag_name': 'v1.6.0'}
    monkeypatch.setattr(pm, 'release', release)
    monkeypatch.setattr(pm, 'select', lambda *args: {})
    monkeypatch.setattr(pm, 'verified_asset', lambda *args: tmp_path / 'report.whl')
    monkeypatch.setattr(pm, 'inspect', lambda *args: ('1.6.0', '1.0.0'))
    monkeypatch.setattr(pm.metadata, 'requires', lambda name: ['livingproof-common==1.0.0'])
    monkeypatch.setattr(pm.subprocess, 'run', lambda *args, **kw: pytest.fail('mutation'))
    with pytest.raises(Exception, match='Common release not found'):
        pm.install(pm.REPORTER, '1.6.0')


def _plan_without_common(monkeypatch, tmp_path):
    monkeypatch.setattr(pm, 'require_virtualenv', lambda: None)
    monkeypatch.setattr(pm, 'release', lambda *args: {'tag_name': 'v2.0.0'})
    monkeypatch.setattr(pm, 'select', lambda *args: {})
    monkeypatch.setattr(pm, 'verified_asset', lambda *args: tmp_path / 'reporter.whl')
    monkeypatch.setattr(pm, 'inspect', lambda *args: ('2.0.0', None))


def test_install_uses_uv_when_the_environment_has_no_pip(monkeypatch, tmp_path):
    _plan_without_common(monkeypatch, tmp_path)
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if args[1:3] == ['-m', 'pip'] else 0)

    monkeypatch.setattr(pm.subprocess, 'run', fake_run)
    monkeypatch.setattr(pm.shutil, 'which', lambda name: '/opt/bin/uv' if name == 'uv' else None)
    monkeypatch.setattr(pm, 'run', lambda args: '2.0.0')
    pm.install(pm.REPORTER, '2.0.0')
    assert calls[-1] == ['/opt/bin/uv', 'pip', 'install', '--python', pm.sys.executable,
                         '--only-binary=:all:', str(tmp_path / 'reporter.whl')]


def test_install_without_pip_or_uv_fails_before_installing(monkeypatch, tmp_path):
    _plan_without_common(monkeypatch, tmp_path)
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(pm.subprocess, 'run', fake_run)
    monkeypatch.setattr(pm.shutil, 'which', lambda name: None)
    with pytest.raises(Exception, match='Neither pip nor uv'):
        pm.install(pm.REPORTER, '2.0.0')
    assert all(args[1:3] == ['-m', 'pip'] and 'install' not in args for args in calls)


def test_dry_run_without_pip_or_uv_shows_the_plan_and_warns(monkeypatch, tmp_path):
    _plan_without_common(monkeypatch, tmp_path)
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(pm.subprocess, 'run', fake_run)
    monkeypatch.setattr(pm.shutil, 'which', lambda name: None)
    result = CliRunner().invoke(main, ['plugins', 'install', pm.REPORTER, '--dry-run'])
    assert result.exit_code == 0, result.output
    assert 'Verified SHA256SUMS: reporter.whl' in result.output
    assert 'Warning: Neither pip nor uv' in result.output
    assert 'Dry run: verified plan only' in result.output
    assert all('install' not in args for args in calls)


def test_missing_asset():
    with pytest.raises(Exception, match='compatible wheel asset'):
        pm.select(pm.REPORTER, {'tag_name': 'v1', 'assets': []})


def test_externally_managed_context(monkeypatch, tmp_path):
    monkeypatch.setattr(pm.sys, 'prefix', '/usr')
    monkeypatch.setattr(pm.sys, 'base_prefix', '/usr')
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name:
                        SimpleNamespace(locate_file=lambda name: tmp_path / name))
    monkeypatch.setattr(pm.shutil, 'which', lambda name: None)
    monkeypatch.setattr(pm.sysconfig, 'get_path', lambda name: str(tmp_path))
    (tmp_path / 'EXTERNALLY-MANAGED').touch()
    with pytest.raises(Exception, match='PEP 668'):
        pm.require_virtualenv()
    (tmp_path / 'EXTERNALLY-MANAGED').unlink()
    with pytest.raises(Exception, match='Unsupported root installation context'):
        pm.require_virtualenv()


def test_optional_api_token_never_sent_to_assets(monkeypatch):
    from io import BytesIO
    headers = []
    monkeypatch.setenv('LIVINGPROOF_GITHUB_TOKEN', 'test-only-token')
    def opened(req, timeout):
        headers.append(dict(req.header_items()))
        return BytesIO(b'{}')
    monkeypatch.setattr(pm, 'urlopen', opened)
    monkeypatch.setattr(pm, 'build_opener', lambda handler: SimpleNamespace(open=opened))
    pm.request('https://api.github.com/repos/Living-Proof-Labs/livingproof/releases')
    pm.request('https://github.com/Living-Proof-Labs/livingproof/releases/download/v1/SHA256SUMS')
    assert headers[0]['Authorization'] == 'Bearer test-only-token'
    assert 'Authorization' not in headers[1]


def test_authenticated_redirect_refuses_credential_forwarding():
    with pytest.raises(Exception, match='no credentials forwarded'):
        pm.NoAuthenticatedRedirect().redirect_request(None, None, 302, '', {}, 'https://evil')


@pytest.mark.parametrize('url', [
    'http://api.github.com/repos/Living-Proof-Labs/livingproof/releases',
    'https://api.github.com.evil.invalid/releases',
    'https://api.github.com@evil.invalid/releases',
    'https://release-assets.githubusercontent.com/example',
    'https://github.com/Living-Proof-Labs/livingproof/releases/download/v1/SHA256SUMS',
])
def test_token_requires_exact_https_api_origin(monkeypatch, url):
    from io import BytesIO
    monkeypatch.setenv('LIVINGPROOF_GITHUB_TOKEN', 'test-only-token')
    def opened(req, timeout):
        assert req.get_header('Authorization') is None
        return BytesIO(b'{}')
    monkeypatch.setattr(pm, 'urlopen', opened)
    monkeypatch.setattr(pm, 'build_opener', lambda handler: pytest.fail('authenticated opener'))
    assert pm.request(url) == b'{}'


def test_api_error_does_not_log_token_or_response_details(monkeypatch):
    token = 'test-only-token-never-log'
    monkeypatch.setenv('LIVINGPROOF_GITHUB_TOKEN', token)
    def denied(req, timeout):
        assert req.get_header('Authorization') == 'Bearer ' + token
        raise HTTPError(req.full_url, 403, token, {'Authorization': token}, None)
    monkeypatch.setattr(pm, 'build_opener', lambda handler: SimpleNamespace(open=denied))
    result = CliRunner().invoke(main, ['plugins', 'versions', pm.REPORTER])
    assert result.exit_code == 1
    assert 'rate limit or access restriction' in result.output
    assert token not in result.output
    assert 'Authorization' not in result.output


def test_status_help_documents_overview_and_named_use(monkeypatch):
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    result = CliRunner().invoke(main, ['plugins', 'status', '--help'], terminal_width=120)
    assert result.exit_code == 0
    assert pm.REPORTER in result.output
    assert pm.VERIFIER in result.output
    assert 'Without NAME' in result.output
    assert 'With NAME' in result.output


def test_common_dependency_is_excluded_from_recognized_plugins(monkeypatch):
    assert pm.COMMON in pm.REGISTRY
    assert pm.COMMON not in pm.RECOGNIZED_PLUGINS
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    for action in ('status', 'install', 'versions'):
        assert CliRunner().invoke(main, ['plugins', action, pm.COMMON]).exit_code == 2


def test_status_overview_all_missing_offline_exits_zero(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(pm.metadata, 'distribution', absent)
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))
    monkeypatch.setattr(pm, 'install', lambda *args, **kwargs: pytest.fail('unexpected install'))
    result = CliRunner().invoke(main, ['plugins', 'status'])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        f'{pm.REPORTER}: not installed',
        f'{pm.RESULTS}: not installed',
        f'{pm.RESULTS_GITHUB_ACTIONS}: not installed',
        f'{pm.ROBOT}: not installed',
        f'{pm.SIM}: not installed',
        f'{pm.VERIFIER}: not installed',
    ]


def test_status_overview_and_named_installed_version(monkeypatch):
    import click

    @click.command()
    def report_cmd():
        pass

    @click.command()
    def results_cmd():
        pass

    @click.command()
    def rga_cmd():
        pass

    @click.command()
    def robot_cmd():
        pass

    @click.command()
    def sim_cmd():
        pass

    @click.command()
    def verify_cmd():
        pass

    dists = {
        pm.REPORTER: SimpleNamespace(version='3.0.1', name=pm.REPORTER),
        pm.RESULTS: SimpleNamespace(version='1.1.0', name=pm.RESULTS),
        pm.RESULTS_GITHUB_ACTIONS: SimpleNamespace(version='1.1.0', name=pm.RESULTS_GITHUB_ACTIONS),
        pm.ROBOT: SimpleNamespace(version='0.0.4', name=pm.ROBOT),
        pm.SIM: SimpleNamespace(version='0.0.5', name=pm.SIM),
        pm.VERIFIER: SimpleNamespace(version='1.0.0', name=pm.VERIFIER),
    }
    eps = [
        SimpleNamespace(name='report', dist=dists[pm.REPORTER], load=lambda: report_cmd),
        SimpleNamespace(name='results', dist=dists[pm.RESULTS], load=lambda: results_cmd),
        SimpleNamespace(name='results-github-actions', dist=dists[pm.RESULTS_GITHUB_ACTIONS], load=lambda: rga_cmd),
        SimpleNamespace(name='robot', dist=dists[pm.ROBOT], load=lambda: robot_cmd),
        SimpleNamespace(name='sim', dist=dists[pm.SIM], load=lambda: sim_cmd),
        SimpleNamespace(name='verifier', dist=dists[pm.VERIFIER], load=lambda: verify_cmd),
    ]
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: dists[name])
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: eps)
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))

    overview = CliRunner().invoke(main, ['plugins', 'status'])
    assert overview.exit_code == 0
    assert overview.output.splitlines() == [
        f'{pm.REPORTER}: installed (3.0.1)',
        f'{pm.RESULTS}: installed (1.1.0)',
        f'{pm.RESULTS_GITHUB_ACTIONS}: installed (1.1.0)',
        f'{pm.ROBOT}: installed (0.0.4)',
        f'{pm.SIM}: installed (0.0.5)',
        f'{pm.VERIFIER}: installed (1.0.0)',
    ]

    named = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert named.exit_code == 0
    assert named.output == f'{pm.REPORTER} 3.0.1\n'

    named_verifier = CliRunner().invoke(main, ['plugins', 'status', pm.VERIFIER])
    assert named_verifier.exit_code == 0
    assert named_verifier.output == f'{pm.VERIFIER} 1.0.0\n'


def test_status_overview_mixed_plugins_in_sorted_order(monkeypatch):
    import click

    @click.command()
    def cmd():
        pass

    monkeypatch.setattr(pm, 'RECOGNIZED_PLUGINS', {
        'zebra-plugin': 'zebra',
        'alpha-plugin': 'alpha',
    })
    alpha_dist = SimpleNamespace(version='2.1.0', name='alpha-plugin')
    alpha_ep = SimpleNamespace(name='alpha', dist=alpha_dist, load=lambda: cmd)

    def distribution(name):
        if name == 'alpha-plugin':
            return alpha_dist
        raise pm.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(pm.metadata, 'distribution', distribution)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [alpha_ep])
    monkeypatch.setattr(pm, 'request', lambda url: pytest.fail('unexpected network'))

    result = CliRunner().invoke(main, ['plugins', 'status'])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        'alpha-plugin: installed (2.1.0)',
        'zebra-plugin: not installed',
    ]


@pytest.mark.parametrize('raw_version', [None, '', '   '])
def test_status_explicit_when_version_metadata_unavailable(monkeypatch, raw_version):
    import click

    @click.command()
    def report_cmd():
        pass

    monkeypatch.setattr(pm, 'RECOGNIZED_PLUGINS', {pm.REPORTER: 'report'})
    dist = SimpleNamespace(version=raw_version, name=pm.REPORTER)
    ep = SimpleNamespace(name='report', dist=dist, load=lambda: report_cmd)
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: dist)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [ep])

    overview = CliRunner().invoke(main, ['plugins', 'status'])
    assert overview.exit_code == 0
    assert overview.output == f'{pm.REPORTER}: installed (version unavailable)\n'

    named = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert named.exit_code == 0
    assert named.output == f'{pm.REPORTER} version unavailable\n'


def test_status_overview_unusable_plugin_reports_all_rows_and_exits_one(monkeypatch):
    monkeypatch.setattr(pm, 'RECOGNIZED_PLUGINS', {
        'alpha-plugin': 'alpha',
        pm.REPORTER: 'report',
    })
    reporter_dist = SimpleNamespace(version='3.0.1', name=pm.REPORTER)

    def distribution(name):
        if name == pm.REPORTER:
            return reporter_dist
        raise pm.metadata.PackageNotFoundError(name)

    broken_ep = SimpleNamespace(
        name='report',
        dist=reporter_dist,
        load=lambda: (_ for _ in ()).throw(ImportError('missing dep')),
    )
    monkeypatch.setattr(pm.metadata, 'distribution', distribution)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [broken_ep])

    result = CliRunner().invoke(main, ['plugins', 'status'])
    assert result.exit_code == 1
    assert 'alpha-plugin: not installed' in result.output
    assert f'{pm.REPORTER}: unusable (3.0.1)' in result.output
    assert 'missing dep' in result.output


def test_status_inspection_error_is_not_reported_as_not_installed(monkeypatch):
    def broken_distribution(name):
        raise PermissionError('unreadable dist-info')

    monkeypatch.setattr(pm.metadata, 'distribution', broken_distribution)

    overview = CliRunner().invoke(main, ['plugins', 'status'])
    assert overview.exit_code == 1
    assert 'not installed' not in overview.output
    assert 'inspection error' in overview.output
    assert 'unreadable dist-info' in overview.output

    named = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert named.exit_code == 1
    assert 'not installed' not in named.output
    assert 'unreadable dist-info' in named.output


def test_status_entry_points_inspection_error(monkeypatch):
    dist = SimpleNamespace(version='3.0.1', name=pm.REPORTER)
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: dist)
    monkeypatch.setattr(
        pm.metadata,
        'entry_points',
        lambda **kw: (_ for _ in ()).throw(RuntimeError('corrupt entry_points.txt')),
    )

    result = CliRunner().invoke(main, ['plugins', 'status'])
    assert result.exit_code == 1
    assert 'inspection error' in result.output
    assert 'corrupt entry_points.txt' in result.output


def test_status_overview_empty_registry(monkeypatch):
    monkeypatch.setattr(pm, 'RECOGNIZED_PLUGINS', {})
    result = CliRunner().invoke(main, ['plugins', 'status'])
    assert result.exit_code == 0
    assert result.output == 'No recognized plugins are configured.\n'



@pytest.mark.parametrize('broken_field', ['missing_name', 'raising_name', 'raising_dist'])
def test_status_owner_inspection_error_preserves_other_rows(monkeypatch, broken_field):
    import click

    class UnreadableOwner:
        @property
        def name(self):
            raise PermissionError('unreadable owner metadata')

    class UnreadableEntry:
        name = 'report'

        @property
        def dist(self):
            raise PermissionError('unreadable owner distribution')

    owner = SimpleNamespace(name=None) if broken_field == 'missing_name' else UnreadableOwner()
    broken = (UnreadableEntry() if broken_field == 'raising_dist' else
              SimpleNamespace(name='report', dist=owner))
    good_dist = SimpleNamespace(name='zebra-plugin', version='2.1.0')
    good = SimpleNamespace(name='zebra', dist=good_dist, load=lambda: click.Command('zebra'))
    monkeypatch.setattr(pm, 'RECOGNIZED_PLUGINS', {
        'zebra-plugin': 'zebra', pm.REPORTER: 'report', 'alpha-plugin': 'alpha',
    })

    def distribution(name):
        if name == 'alpha-plugin':
            raise pm.metadata.PackageNotFoundError(name)
        return good_dist if name == 'zebra-plugin' else SimpleNamespace(version='3.0.1')

    monkeypatch.setattr(pm.metadata, 'distribution', distribution)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [broken, good])
    monkeypatch.setattr(pm, 'request', lambda *a, **kw: pytest.fail('unexpected network'))
    monkeypatch.setattr(pm, 'install', lambda *a, **kw: pytest.fail('unexpected install'))

    status = pm.inspect_plugin(pm.REPORTER)
    assert status.state == 'error'
    assert status.version == '3.0.1'
    diagnostic = 'missing or invalid Name' if broken_field == 'missing_name' else 'unreadable owner'
    assert diagnostic in status.detail
    overview = CliRunner().invoke(main, ['plugins', 'status'])
    assert overview.exit_code == 1
    assert isinstance(overview.exception, SystemExit)
    rows = overview.output.splitlines()
    assert rows[0] == 'alpha-plugin: not installed'
    assert rows[1].startswith(f'{pm.REPORTER}: inspection error - ')
    assert diagnostic in rows[1]
    assert rows[2] == 'zebra-plugin: installed (2.1.0)'
    assert 'reinstall the affected plugin' in overview.output
    assert 'Traceback' not in overview.output

    named = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert named.exit_code == 1
    assert isinstance(named.exception, SystemExit)
    assert diagnostic in named.output


def test_status_entry_point_filtering_error(monkeypatch):
    class UnreadableEntry:
        @property
        def name(self):
            raise PermissionError('unreadable entry point name')

    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: SimpleNamespace(version='3.0.1'))
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: [UnreadableEntry()])
    status = pm.inspect_plugin(pm.REPORTER)
    assert status.state == 'error'
    assert 'unreadable entry point name' in status.detail


@pytest.mark.parametrize('entry_case', ['missing', 'ambiguous', 'no_owner', 'wrong_owner'])
def test_status_unusable_entry_point_ownership_unchanged(monkeypatch, entry_case):
    dist = SimpleNamespace(version='3.0.1', name=pm.REPORTER)
    owner = None if entry_case == 'no_owner' else SimpleNamespace(name='other-plugin')
    entry = SimpleNamespace(name='report', dist=owner,
                            load=lambda: pytest.fail('unexpected entry point load'))
    entries = [] if entry_case == 'missing' else [entry]
    if entry_case == 'ambiguous':
        entries.append(entry)
    monkeypatch.setattr(pm.metadata, 'distribution', lambda name: dist)
    monkeypatch.setattr(pm.metadata, 'entry_points', lambda **kw: entries)
    status = pm.inspect_plugin(pm.REPORTER)
    assert status.state == 'unusable'
    assert 'missing or ambiguous' in status.detail
    named = CliRunner().invoke(main, ['plugins', 'status', pm.REPORTER])
    assert named.exit_code == 1
    assert 'missing or ambiguous' in named.output
