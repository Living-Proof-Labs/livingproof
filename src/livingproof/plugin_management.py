# SPDX-License-Identifier: Apache-2.0
"""Explicit, checksum-verified installation from known release repositories."""
from dataclasses import dataclass
import email
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
import zipfile

import click
from packaging.requirements import Requirement
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version, InvalidVersion

REPORTER = 'livingproof-capability-report'
COMMON = 'livingproof-common'
REGISTRY = {REPORTER: ('Living-Proof-Labs/livingproof-capability-report', REPORTER),
            COMMON: ('Living-Proof-Labs/livingproof-common', 'python3-livingproof-common')}
# Recognized CLI plugins and their expected entry-point name; excludes non-plugin
# downloadable dependencies such as livingproof-common.
RECOGNIZED_PLUGINS = {REPORTER: 'report'}
# Gateway responses and dropped connections only. Four attempts; delays double
# from the base, each delay is capped, and the waits stay under the total cap.
TRANSIENT_STATUS = frozenset({502, 503, 504})
RELEASE_ATTEMPTS = 4
RELEASE_RETRY_BASE_SECONDS = 0.5
RELEASE_RETRY_MAX_DELAY_SECONDS = 1.0
RELEASE_RETRY_TOTAL_CAP_SECONDS = 3.0


def fail(message):
    raise click.ClickException(message)


class NoAuthenticatedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fail('Authenticated release API request redirected unexpectedly; no credentials forwarded.')


def pause(seconds):
    time.sleep(seconds)


def transient_release_failure(exc):
    """HTTP 502/503/504, connection resets, and those failures wrapped by URLError."""
    if isinstance(exc, HTTPError):
        return exc.code in TRANSIENT_STATUS
    reason = exc.reason if isinstance(exc, URLError) else exc
    return isinstance(reason, (ConnectionError, TimeoutError))


def retry_delay(index, elapsed):
    proposed = min(RELEASE_RETRY_BASE_SECONDS * (2 ** index), RELEASE_RETRY_MAX_DELAY_SECONDS)
    remaining = RELEASE_RETRY_TOTAL_CAP_SECONDS - elapsed
    if proposed < remaining:
        return proposed
    return max(0.0, remaining)


def report_release_failure(exc):
    if isinstance(exc, HTTPError):
        if exc.code in (403, 429):
            fail('GitHub API rate limit or access restriction. Retry later; no installation performed.')
        if exc.code == 404:
            fail('Release or asset not found. Use livingproof plugins versions ' + REPORTER + '.')
        fail(f'Release request failed (HTTP {exc.code}). Retry when the service is available.')
    fail(f'Cannot download release data (offline, timeout or network failure): {exc}. Retry online.')


def request(url):
    headers = {'User-Agent': 'livingproof-plugin-manager',
               'Accept': 'application/vnd.github+json'}
    # Optional existing CI token is scoped to the API host, never release downloads.
    token = os.environ.get('LIVINGPROOF_GITHUB_TOKEN')
    open_request = urlopen
    parsed = urlparse(url)
    if token and (parsed.scheme, parsed.netloc) == ('https', 'api.github.com'):
        headers['Authorization'] = 'Bearer ' + token
        open_request = build_opener(NoAuthenticatedRedirect()).open
    elapsed = 0.0
    for attempt in range(RELEASE_ATTEMPTS):
        try:
            with open_request(Request(url, headers=headers), timeout=30) as response:
                data = response.read(128 * 1024 * 1024 + 1)
                if len(data) > 128 * 1024 * 1024:
                    fail('Release response exceeds the 128 MiB safety limit.')
                return data
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            if attempt + 1 == RELEASE_ATTEMPTS or not transient_release_failure(exc):
                report_release_failure(exc)
            delay = retry_delay(attempt, elapsed)
            pause(delay)
            elapsed += delay


def api(name, suffix):
    try:
        return json.loads(request(f'https://api.github.com/repos/{REGISTRY[name][0]}/releases{suffix}'))
    except (ValueError, TypeError):
        fail('GitHub returned invalid release metadata. Retry later.')


def release(name, version):
    if version:
        version = version.removeprefix('v')
        if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:[a-zA-Z0-9.+-]*)', version):
            fail('Version must be a release version such as 3.0.1, not a URL or repository name.')
        result = api(name, '/tags/' + quote('v' + version, safe=''))
    else:
        result = api(name, '/latest')
    if not isinstance(result, dict) or result.get('draft') or not result.get('tag_name'):
        fail('No published release found. Select a published version explicitly.')
    return result


def asset_url(name, asset):
    url = asset.get('browser_download_url', '')
    parsed = urlparse(url)
    prefix = '/' + REGISTRY[name][0] + '/releases/download/'
    if parsed.scheme != 'https' or parsed.netloc != 'github.com' or not parsed.path.startswith(prefix):
        fail('Release asset URL is outside the trusted repository.')
    filename = asset.get('name', '')
    if not filename or Path(filename).name != filename or '\\' in filename:
        fail('Release asset has an unsafe filename.')
    return url


def verified_asset(name, rel, asset, directory):
    sums = [a for a in rel.get('assets', []) if a.get('name') == 'SHA256SUMS']
    if len(sums) != 1:
        fail(f"Release {rel['tag_name']} must publish exactly one SHA256SUMS asset.")
    try:
        lines = request(asset_url(name, sums[0])).decode('utf-8').splitlines()
    except UnicodeError:
        fail('Published SHA256SUMS is not valid UTF-8.')
    expected = [parts[0].lower() for line in lines if len(parts := line.split()) == 2
                and parts[1].lstrip('*') == asset['name']]
    if len(expected) != 1 or not re.fullmatch('[0-9a-f]{64}', expected[0]):
        fail(f"Missing or ambiguous SHA256SUMS entry for {asset['name']}.")
    content = request(asset_url(name, asset))
    if hashlib.sha256(content).hexdigest() != expected[0]:
        fail(f"Checksum mismatch for {asset['name']}; nothing installed. Retry from a trusted release.")
    path = directory / asset['name']
    path.write_bytes(content)
    path.chmod(0o644)
    return path


def run(args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.PIPE).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        fail(f"Cannot run {shlex.join(args)}: {getattr(exc, 'stderr', '') or exc}")


def context():
    """Inspect the running root distribution, never infer installation from OS alone."""
    root = metadata.distribution('livingproof')
    if sys.prefix != sys.base_prefix:
        return 'wheel'
    origin = Path(root.locate_file('livingproof/cli.py')).resolve()
    if shutil.which('dpkg-query'):
        owned = subprocess.run(['dpkg-query', '-S', str(origin)], capture_output=True, text=True)
        state = subprocess.run(['dpkg-query', '-W', '-f=${Status}', 'livingproof'],
                               capture_output=True, text=True)
        if (owned.returncode == 0 and owned.stdout.startswith('livingproof: ')
                and state.stdout == 'install ok installed'):
            return 'deb'
    if Path(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED').exists():
        fail('This Python is externally managed (PEP 668). Install livingproof in a virtual '
             'environment, or use its Debian package. System pip overrides are not supported.')
    # A non-venv wheel install can be ambiguous (user site, prefix, multiple interpreters).
    fail('Unsupported root installation context. Install livingproof in a virtual environment '
         'with python3 -m venv ENV and use ENV/bin/livingproof, or use the official Debian package.')


def select(name, rel, mode):
    candidates = []
    architecture = run(['dpkg', '--print-architecture']) if mode == 'deb' else None
    for asset in rel.get('assets', []):
        filename = asset.get('name', '')
        if mode == 'wheel' and filename.endswith('.whl'):
            try:
                dist, _, _, tags = parse_wheel_filename(filename)
            except ValueError:
                continue
            if dist == canonicalize_name(name) and tags.intersection(sys_tags()):
                candidates.append(asset)
        elif (mode == 'deb' and filename.startswith(REGISTRY[name][1] + '_')
              and filename.endswith('.deb')
              and filename.rsplit('_', 1)[-1][:-4] in ('all', architecture)):
            candidates.append(asset)
    if len(candidates) != 1:
        fail(f'{name} {rel["tag_name"]}: expected one compatible {mode} asset; found '
             f'{len(candidates)}. Choose another published version or supported environment.')
    return candidates[0]


def inspect(path, name, rel, mode):
    if mode == 'wheel':
        try:
            with zipfile.ZipFile(path) as archive:
                files = [n for n in archive.namelist() if n.endswith('.dist-info/METADATA')]
                if len(files) != 1:
                    fail('Wheel must contain one distribution metadata record.')
                info = email.message_from_bytes(archive.read(files[0]))
            if canonicalize_name(info['Name']) != canonicalize_name(name):
                fail('Wheel distribution does not match the requested plugin.')
            version = info['Version']
            from packaging.specifiers import SpecifierSet
            if info['Requires-Python'] and Version('.'.join(map(str, sys.version_info[:3]))) not in SpecifierSet(info['Requires-Python']):
                fail('Release does not support this Python version. Select a compatible release.')
            dependencies = [Requirement(r) for r in info.get_all('Requires-Dist', [])]
            common = [r for r in dependencies if r.name == COMMON and
                      (r.marker is None or r.marker.evaluate())]
            pin = None
            if common:
                specs = list(common[0].specifier)
                if len(common) != 1 or common[0].url or len(specs) != 1 or specs[0].operator != '==':
                    fail('Common dependency must declare one exact version.')
                pin = specs[0].version
        except (zipfile.BadZipFile, ValueError, TypeError, KeyError) as exc:
            fail(f'Invalid wheel metadata: {exc}')
    else:
        if run(['dpkg-deb', '-f', str(path), 'Package']) != REGISTRY[name][1]:
            fail('Debian package identity does not match the requested plugin.')
        arch = run(['dpkg-deb', '-f', str(path), 'Architecture'])
        if arch not in ('all', run(['dpkg', '--print-architecture'])):
            fail(f'Incompatible Debian architecture: {arch}.')
        version = run(['dpkg-deb', '-f', str(path), 'Version'])
        dependencies = run(['dpkg-deb', '-f', str(path), 'Depends'])
        pins = re.findall(r'python3-livingproof-common\s*\(=\s*([^ )]+)\)', dependencies)
        if 'python3-livingproof-common' in dependencies and len(pins) != 1:
            fail('Common dependency must declare one exact version.')
        pin = pins[0] if pins else None
    try:
        if Version(version) != Version(rel['tag_name'].removeprefix('v')):
            fail('Artifact version differs from its published release tag.')
    except InvalidVersion:
        fail('Release has an unsupported version format.')
    return version, pin


@dataclass(frozen=True)
class PluginStatus:
    name: str
    state: str
    version: str | None = None
    detail: str | None = None


def _distribution_version(dist):
    try:
        version = dist.version
    except Exception:
        return None
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip()


def inspect_plugin(name):
    entry_name = RECOGNIZED_PLUGINS.get(name)
    if not entry_name:
        return PluginStatus(
            name=name,
            state='error',
            detail=f'{name} is not a recognized plugin.',
        )
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return PluginStatus(
            name=name,
            state='not_installed',
            detail=f'{name} is not installed. Run: livingproof plugins install {name}',
        )
    except Exception as exc:
        return PluginStatus(
            name=name,
            state='error',
            detail=f'Cannot inspect {name} package metadata: {type(exc).__name__}: {exc}',
        )
    version = _distribution_version(dist)
    version_text = version if version is not None else 'version unavailable'
    try:
        all_entries = metadata.entry_points(group='livingproof.capability.commands')
        entries = [e for e in all_entries if e.name == entry_name]
        owner = entries[0].dist if len(entries) == 1 else None
        owner_name = None
        if owner:
            owner_name = owner.name
            if not isinstance(owner_name, str) or not owner_name.strip():
                raise ValueError(f'{entry_name} entry point owner has missing or invalid Name metadata')
            owner_name = canonicalize_name(owner_name)
        valid_owner = len(entries) == 1 and bool(owner) and owner_name == name
    except Exception as exc:
        return PluginStatus(
            name=name,
            state='error',
            version=version,
            detail=f'Cannot inspect entry points for {name}: {type(exc).__name__}: {exc}',
        )
    if not valid_owner:
        return PluginStatus(
            name=name,
            state='unusable',
            version=version,
            detail=f'{name} ({version_text}) exists but its {entry_name} entry point is missing or ambiguous.',
        )
    try:
        if not isinstance(entries[0].load(), click.Command):
            raise TypeError('entry point is not a Click command')
    except Exception as exc:
        return PluginStatus(
            name=name,
            state='unusable',
            version=version,
            detail=f'{name} ({version_text}) is installed but unusable: {exc}',
        )
    return PluginStatus(name=name, state='installed', version=version)


def format_status_row(status):
    version_text = status.version if status.version is not None else 'version unavailable'
    if status.state == 'installed':
        return f'{status.name}: installed ({version_text})'
    if status.state == 'not_installed':
        return f'{status.name}: not installed'
    if status.state == 'unusable':
        return f'{status.name}: unusable ({version_text}) - {status.detail}'
    return f'{status.name}: inspection error - {status.detail}'


def status_overview():
    if not RECOGNIZED_PLUGINS:
        click.echo('No recognized plugins are configured.')
        return
    statuses = [inspect_plugin(name) for name in sorted(RECOGNIZED_PLUGINS)]
    for item in statuses:
        click.echo(format_status_row(item))
    problems = [item for item in statuses if item.state in ('unusable', 'error')]
    if problems:
        names = ', '.join(item.name for item in problems)
        fail(f'Plugin inspection failed or found unusable plugins: {names}. '
             'Inspect the environment or reinstall the affected plugin.')


def installed(name):
    status = inspect_plugin(name)
    if status.state != 'installed':
        fail(status.detail)
    return status.version if status.version is not None else 'version unavailable'


def install(name, version, dry_run=False):
    mode = context()
    with tempfile.TemporaryDirectory(prefix='livingproof-plugin-') as temporary:
        directory = Path(temporary)
        rel = release(name, version)
        plugin = verified_asset(name, rel, select(name, rel, mode), directory)
        selected, pin = inspect(plugin, name, rel, mode)
        paths = []
        if pin:
            # Do not let a plugin downgrade/replace common incompatibly with the root.
            for requirement in metadata.requires('livingproof') or []:
                req = Requirement(requirement)
                if req.name == COMMON and Version(pin) not in req.specifier:
                    fail(f'Plugin needs common {pin}, incompatible with root requirement {req}. '
                         'Choose a compatible plugin or upgrade livingproof first.')
            common_release = release(COMMON, pin)
            common = verified_asset(COMMON, common_release,
                                    select(COMMON, common_release, mode), directory)
            inspect(common, COMMON, common_release, mode)
            paths.append(common)
        paths.append(plugin)
        if mode == 'deb':
            command = ['apt-get', 'install', '--yes', '--allow-downgrades',
                       '--fix-broken', '--no-remove', *map(str, paths)]
            target = 'system Debian packages (requires an already privileged process)'
        else:
            command = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
                       '--no-input', '--only-binary=:all:', *map(str, paths)]
            target = f'Python environment {sys.prefix} (current user; no elevation)'
        click.echo(f'Install {name} {selected} into {target}.')
        for path in paths:
            click.echo(f'  Verified SHA256SUMS: {path.name}')
        click.echo('Operation: ' + shlex.join(command))
        if dry_run:
            click.echo('Dry run: verified plan only; no packages installed.')
            return
        if mode == 'deb':
            if os.geteuid() != 0:
                fail('Administrator privileges required. Ask an administrator to run '
                     f'livingproof plugins install {name} --version {selected} from the Debian '
                     'installation. This command never invokes sudo or handles passwords.')
            # apt's unprivileged downloader needs access to verified temporary files.
            directory.chmod(0o755)
        else:
            run([sys.executable, '-m', 'pip', '--version'])
        try:
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                           env={**os.environ, **({"DEBIAN_FRONTEND": "noninteractive"}
                                               if mode == "deb" else {})})
        except (OSError, subprocess.CalledProcessError) as exc:
            fail(f'Package installation failed: {exc}. Package manager may have made partial '
                 'changes; inspect livingproof plugins status and retry the explicit install.')
        # Probe in a fresh interpreter so metadata/import caches cannot claim stale success.
        result = run([sys.executable, '-c',
                      'from livingproof.plugin_management import installed; '
                      f'print(installed({name!r}))'])
        if result != selected:
            fail(f'Installed version {result} differs from requested {selected}. Check environment paths.')
        click.echo(f'Installed {name} {result}. Try: livingproof capability report --help')


def install_candidate(name, manifest, digest, version, source_commit, dry_run):
    """Install a caller-approved local Verifier build; never resolve or fetch dependencies."""
    from packaging.specifiers import SpecifierSet
    if name != 'capability-verifier' or context() != 'wheel':
        fail('Local candidates require capability-verifier in a virtual environment.')
    if not re.fullmatch(r'[0-9a-f]{64}', digest or ''):
        fail('Candidate requires an exact manifest SHA-256.')
    if not re.fullmatch(r'[0-9a-f]{40}', source_commit or '') or not version:
        fail('Candidate requires an exact source commit and version.')
    manifest = Path(manifest)
    if manifest.is_symlink() or not manifest.is_file():
        fail('Candidate manifest must be a regular file, not a symlink.')
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        fail('Candidate manifest checksum mismatch.')
    try:
        plan = json.loads(raw)
        if (plan['format'] != 'livingproof-verifier-candidate-1'
                or plan['source_commit'] != source_commit
                or plan['version'] != version):
            fail('Candidate source/version binding mismatch.')
        entries = plan['packages']
        if not isinstance(entries, list) or not entries:
            fail('Candidate requires a locked dependency closure.')
        locked = {}
        for item in entries:
            key = canonicalize_name(item['name'])
            if key in locked or key != item['name']:
                fail('Duplicate or noncanonical candidate package name.')
            Version(item['version'])
            locked[key] = item
        if locked[name]['version'] != version:
            fail('Candidate package version mismatch.')
    except (ValueError, TypeError, KeyError) as exc:
        fail(f'Invalid candidate manifest: {exc}')

    # Snapshot approved bytes before pip can use them; no unchecked find-links directory.
    with tempfile.TemporaryDirectory(prefix='livingproof-candidate-') as temporary:
        staged, infos = {}, {}
        for key, item in locked.items():
            try:
                existing = metadata.distribution(key)
            except metadata.PackageNotFoundError:
                existing = None
            if existing and existing.version == item['version']:
                if key == name:
                    try:
                        origin = json.loads(existing.read_text('direct_url.json') or '{}')
                        same_wheel = origin['archive_info']['hashes']['sha256'] == item['sha256']
                    except (ValueError, TypeError, KeyError):
                        same_wheel = False
                    if not same_wheel:
                        fail('Installed candidate lacks the exact approved wheel hash; use a clean environment.')
                infos[key] = existing.metadata
                continue
            if existing:
                fail(f'{key}: installed version differs or candidate already exists; use a clean environment.')
            filename = item.get('wheel', '')
            if not filename or Path(filename).name != filename or '\\' in filename:
                fail(f'{key}: missing or unsafe wheel path.')
            path = manifest.parent / filename
            if path.is_symlink() or not path.is_file():
                fail(f'{key}: missing wheel or symlink refused.')
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != item.get('sha256'):
                fail(f'{key}: wheel checksum mismatch.')
            try:
                dist, wheel_version, _, tags = parse_wheel_filename(filename)
                if (dist != key or str(wheel_version) != item['version']
                        or not tags.intersection(sys_tags())):
                    fail(f'{key}: incompatible wheel identity/platform.')
                from io import BytesIO
                with zipfile.ZipFile(BytesIO(data)) as archive:
                    records = [p for p in archive.namelist() if p.endswith('.dist-info/METADATA')]
                    if len(records) != 1:
                        fail(f'{key}: expected one metadata record.')
                    info = email.message_from_bytes(archive.read(records[0]))
                if canonicalize_name(info['Name']) != key or info['Version'] != item['version']:
                    fail(f'{key}: wheel metadata identity mismatch.')
                if (info['Requires-Python'] and Version('.'.join(map(str, sys.version_info[:3])))
                        not in SpecifierSet(info['Requires-Python'])):
                    fail(f'{key}: incompatible Python.')
            except (ValueError, TypeError, KeyError, zipfile.BadZipFile) as exc:
                fail(f'{key}: invalid wheel: {exc}')
            target = Path(temporary) / filename
            target.write_bytes(data)
            staged[key], infos[key] = target, info

        def check_requirements(owner, info, closure):
            for raw_requirement in info.get_all('Requires-Dist', []):
                requirement = Requirement(raw_requirement)
                if requirement.marker and not requirement.marker.evaluate({'extra': ''}):
                    continue
                dependency = canonicalize_name(requirement.name)
                if requirement.extras:
                    fail(f'{owner}: extras are not supported in candidate closure.')
                entry = locked.get(dependency)
                if entry is None:
                    if closure:
                        fail(f'{owner}: missing locked dependency {dependency}.')
                    continue
                if Version(entry['version']) not in requirement.specifier:
                    fail(f'{owner}: incompatible locked dependency {dependency}.')
                if requirement.url and entry.get('source') != requirement.url:
                    fail(f'{owner}: dependency source mismatch for {dependency}.')
        try:
            for key, info in infos.items():
                check_requirements(key, info, True)
            # New dependencies must not break any already-installed distribution.
            for installed_distribution in metadata.distributions():
                check_requirements(installed_distribution.metadata['Name'],
                                   installed_distribution.metadata, False)
        except (ValueError, TypeError) as exc:
            fail(f'Invalid dependency metadata: {exc}')
        click.echo(f'Verified candidate {name} {version}, caller-bound source {source_commit}.')
        click.echo('Preserve installed: ' + ', '.join(sorted(set(locked) - set(staged))))
        if not staged:
            click.echo('All exact packages already installed; no installation performed.')
            return
        if dry_run:
            click.echo('Dry run: offline verified plan; no packages installed.')
            return
        command = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
                   '--no-input', '--no-index', '--no-deps', *map(str, staged.values())]
        try:
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                           env={**{k: v for k, v in os.environ.items() if not k.startswith('PIP_')},
                                'PIP_CONFIG_FILE': os.devnull})
        except (OSError, subprocess.CalledProcessError) as exc:
            fail(f'Candidate installation failed; environment may be partially changed: {exc}')
        click.echo(f'Installed {name} {version}; no release identity inferred.')


@click.group()
def plugins():
    """Explicitly manage known plugins. Help/status never install packages.

    Exit codes: 0 success; 1 absent/broken plugin, download or installation failure;
    2 invalid command/options. Install never prompts or elevates privileges.
    """


@plugins.command('install')
@click.argument('name', type=click.Choice((*RECOGNIZED_PLUGINS, 'capability-verifier')))
@click.option('--candidate', type=click.Path(path_type=Path), help='Local Verifier candidate manifest; offline virtual environments only.')
@click.option('--manifest-sha256', help='Independently approved candidate manifest digest.')
@click.option('--source-commit', help='Expected exact candidate source commit.')
@click.option('--version', help='Exact published version (optional v prefix); default: latest stable.')
@click.option('--dry-run', is_flag=True, help='Download and verify the full plan without installing.')
def install_command(name, version, dry_run, candidate, manifest_sha256, source_commit):
    """Install verified official release artifacts and their exact common dependency.

    Debian-owned root uses apt; virtual-environment root uses that Python's pip.
    Requires network access. HTTP 502, 503 and 504 and connection resets are
    retried with bounded backoff; other request errors fail immediately.
    An explicit version may upgrade or downgrade a plugin.
    Repeating an installed version lets the package manager reconcile dependencies.
    No automatic sudo, passwords, system pip override, or interactive prompt.
    """
    if candidate:
        install_candidate(name, candidate, manifest_sha256, version, source_commit, dry_run)
    elif manifest_sha256 or source_commit or name == 'capability-verifier':
        fail('Verifier requires an explicit local candidate manifest, digest, source and version.')
    else:
        install(name, version, dry_run)


@plugins.command()
@click.argument('name', required=False, type=click.Choice(tuple(RECOGNIZED_PLUGINS)))
def status(name):
    """Show local status for all recognized plugins, or one named plugin.

    Without NAME, lists every recognized plugin with its local installation
    status and installed version (exits 0 even when plugins are not installed;
    exits 1 if a plugin is unusable or inspection fails).

    With NAME, prints the usable installed package version for that plugin
    and exits 1 when it is absent or unusable.

    Local and read-only; never installs packages or queries the network.
    """
    if name is None:
        status_overview()
        return
    click.echo(f'{name} {installed(name)}')


@plugins.command()
@click.argument('name', type=click.Choice(tuple(RECOGNIZED_PLUGINS)))
@click.option('--limit', default=20, show_default=True, type=click.IntRange(min=1),
              help='Maximum releases; automatically traverse API pages.')
def versions(name, limit):
    """List published tags and titles, including prereleases, newest API entries first.

    Read-only; requires network. Installation defaults to GitHub's latest stable
    release. Pin a listed version explicitly to select an older release/prerelease.
    """
    count, page = 0, 1
    while count < limit:
        records = api(name, f'?per_page=100&page={page}')
        if not isinstance(records, list):
            fail('GitHub returned invalid release-list metadata.')
        for record in records:
            if record.get('draft'):
                continue
            click.echo(f"{record['tag_name']}\t{record.get('name') or '(untitled)'}")
            count += 1
            if count == limit:
                return
        if len(records) < 100:
            return
        page += 1
