# SPDX-License-Identifier: Apache-2.0
"""Explicit wheel installation in the running interpreter's virtualenv."""
from email.parser import BytesParser
from importlib import metadata
import hashlib
import json
import os
from pathlib import Path
import re
import site
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
import zipfile

import click
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version


def identity(name, version):
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name):
        raise ValueError("Use a distribution name, not a URL, path, extra or option.")
    return canonicalize_name(name), str(Version(version))


HINT = ("Use NAME=VERSION for an exact released version (for example "
        "livingproof-common=1.0.86), or a bare NAME for the latest release.")
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"


VERSION = r"[0-9][0-9A-Za-z.!+_-]*"


def parse_spec(spec):
    """Return (canonical name, normalized exact version or None for the latest)."""
    # Only `NAME=VERSION` and a bare `NAME` exist; anything else (operators, ranges,
    # wildcards, extras, URLs, paths) fails these patterns, so a report names the
    # exact versions that produced it.
    if '==' in spec:
        match = re.fullmatch(f"({NAME})={{2,3}}({VERSION})", spec)
        suggestion = f" Write {match[1]}={match[2]} instead." if match else ''
        raise ValueError(f"Unsupported spec {spec!r}: '==' is not used.{suggestion} {HINT}")
    name, equals, version = spec.partition('=')
    if re.fullmatch(NAME, name) and equals and re.fullmatch(f"[vV]{VERSION}", version):
        raise ValueError(f"Unsupported spec {spec!r}: versions carry no 'v' prefix. "
                         f"Write {name}={version[1:]} instead. {HINT}")
    if re.fullmatch(NAME, name) and not equals:
        return canonicalize_name(name), None
    if re.fullmatch(NAME, name) and re.fullmatch(VERSION, version):
        try:
            return identity(name, version)
        except ValueError:
            pass
    raise ValueError(f"Unsupported spec {spec!r}: not NAME=VERSION or a bare NAME; ranges, "
                     f"wildcards, extras, URLs and paths are not accepted. {HINT}")


def snapshot():
    found = {}
    for dist in metadata.distributions():
        name, version = identity(dist.metadata['Name'], dist.version)
        if name in found:
            raise ValueError(f"Duplicate installed distribution: {name}.")
        found[name] = (version, tuple(dist.requires or ()))
    return found


def active_requirements(requirements):
    for text in requirements:
        req = Requirement(text)
        if req.marker and not req.marker.evaluate({'extra': ''}):
            continue
        if req.url:
            raise ValueError(f"Active direct-URL dependency for {req.name} is unsupported.")
        yield req


def _require_venv():
    if sys.prefix == sys.base_prefix or site.ENABLE_USER_SITE:
        raise ValueError('Use a dedicated virtualenv running Living Proof with pip installed.')
    config = Path(sys.prefix) / 'pyvenv.cfg'
    if not config.is_file() or re.search(r'include-system-site-packages\s*=\s*true',
                                       config.read_text(), re.I):
        raise ValueError('System-site-package environments are unsupported; use a dedicated venv.')


def _check_whole_environment(final):
    # Check the entire resulting environment, including retained packages and
    # reverse dependencies.
    for name, (_, requirements) in final.items():
        for req in active_requirements(requirements):
            req_name = canonicalize_name(req.name)
            installed = final.get(req_name)
            if not installed:
                raise ValueError(
                    f'Plan conflicts with {name}: requires {req}, '
                    f'but {req_name} is not installed.'
                )
            if not req.specifier.contains(installed[0], prereleases=True):
                raise ValueError(
                    f'Plan conflicts with {name}: requires {req}, '
                    f'but {req_name}=={installed[0]} is installed.'
                )


def pip(args):
    # Disable every pip configuration source, including site/global extra indexes.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('PIP_', 'PYTHON'))}
    env['PIP_CONFIG_FILE'] = os.devnull
    # livingproof install plans with pip's --report, which uv does not provide.
    probe = subprocess.run([sys.executable, '-I', '-m', 'pip', '--version'], env=env,
                           capture_output=True, text=True)
    if probe.returncode:
        raise ValueError(f'livingproof install needs pip, which is not available for '
                         f'{sys.executable}. Install pip into this virtualenv, then retry.')
    result = subprocess.run(
        [sys.executable, '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
         '--no-input', '--no-cache-dir', *args], env=env,
        capture_output=True, text=True,
    )
    if result.returncode:
        raise ValueError('pip refused the operation:\n' + result.stderr[-6000:])


def wheel_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc != 'files.pythonhosted.org'
            or parsed.query or parsed.fragment):
        raise ValueError('Plan contains a non-canonical PyPI wheel URL.')
    filename = unquote(parsed.path.rsplit('/', 1)[-1])
    if Path(filename).name != filename or '/' in filename or '\\' in filename:
        raise ValueError('Invalid wheel filename.')
    return filename


def refuse_unnamed_changes(items, before, targets):
    """The one place that refuses a plan changing an installed package nobody named."""
    for item in items:
        name, proposed = identity(item['metadata']['name'], item['metadata']['version'])
        if name not in targets and name in before and proposed != before[name][0]:
            raise ValueError(f'Plan would change {name} {before[name][0]} -> {proposed}, '
                             'which was not named; name it to change it.')


def stage_plan(report, before, targets, directory):
    if report.get('version') != '1':
        raise ValueError('Unsupported pip report format.')
    refuse_unnamed_changes(report['install'], before, targets)
    final = dict(before)
    selected = []
    seen = set()
    for item in report['install']:
        info = item['metadata']
        name, value = identity(info['name'], info['version'])
        if name in seen:
            raise ValueError('Plan contains duplicates.')
        seen.add(name)
        url = item['download_info']['url']
        filename = wheel_url(url)
        wheel_name, wheel_version, _, _ = parse_wheel_filename(filename)
        if wheel_name != name or wheel_version != Version(value):
            raise ValueError('Wheel identity differs from the selected plan.')
        digest = item['download_info']['archive_info']['hashes']['sha256']
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Missing valid SHA-256 for selected wheel.')
        final[name] = (value, tuple(info.get('requires_dist', ())))
        selected.append((url, filename, digest))
    for target, version in targets.items():
        if target not in seen or (version is not None
                                  and Version(final[target][0]) != Version(version)):
            raise ValueError('Plan does not install the exact requested version.')
    _check_whole_environment(final)
    lines = []
    for url, filename, digest in selected:
        path = directory / filename
        with urlopen(url, timeout=60) as response, path.open('xb') as output:
            wheel_url(response.geturl())
            checksum = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                checksum.update(chunk)
                output.write(chunk)
        if checksum.hexdigest() != digest:
            raise ValueError(f'Wheel checksum mismatch: {filename}.')
        lines.append(f'{path.as_uri()} --hash=sha256:{digest}\n')
    return lines


def parse_checksums(checksums_path):
    """Parse SHA256SUMS lines into ``{filename: sha256_hex}``."""
    entries = {}
    for lineno, raw in enumerate(checksums_path.read_text(encoding='utf-8').splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = re.fullmatch(r'([0-9a-fA-F]{64})\s+[* ]?(.+)', line)
        if not match:
            raise ValueError(f'Malformed SHA256SUMS entry at {checksums_path}:{lineno}.')
        digest = match.group(1).lower()
        filename = Path(match.group(2)).name
        if filename in entries and entries[filename] != digest:
            raise ValueError(f'Conflicting checksums for {filename} in {checksums_path}.')
        entries[filename] = digest
    if not entries:
        raise ValueError(f'No checksums found in {checksums_path}.')
    return entries


def _read_wheel_metadata(wheel_path):
    try:
        with zipfile.ZipFile(wheel_path) as archive:
            metadata_files = [
                name for name in archive.namelist()
                if re.fullmatch(r'[^/]+\.dist-info/METADATA', name)
            ]
            if len(metadata_files) != 1:
                raise ValueError(
                    f'Wheel {wheel_path.name} must contain exactly one .dist-info/METADATA.'
                )
            parsed = BytesParser().parsebytes(archive.read(metadata_files[0]))
    except zipfile.BadZipFile as exc:
        raise ValueError(f'Invalid wheel archive {wheel_path}: {exc}') from exc
    raw_name = parsed.get('Name')
    raw_version = parsed.get('Version')
    if not raw_name or not raw_version:
        raise ValueError(f'Wheel {wheel_path.name} metadata is missing Name or Version.')
    name, version = identity(raw_name, raw_version)
    requires_python = parsed.get('Requires-Python')
    requires = tuple(parsed.get_all('Requires-Dist') or ())
    return name, version, requires, requires_python


def _stage_artifact(artifact, work, expected_digest):
    """Copy a wheel into ``work`` while hashing the copied bytes; return the staged path.

    Everything after this point (metadata, plan, pip) uses the staged copy, so the
    verified bytes are the bytes that are inspected and installed.
    """
    staged = work / artifact.name
    checksum = hashlib.sha256()
    with artifact.open('rb') as src, staged.open('xb') as dst:
        while chunk := src.read(1024 * 1024):
            checksum.update(chunk)
            dst.write(chunk)
    if checksum.hexdigest() != expected_digest:
        raise ValueError(f'Wheel checksum mismatch: {artifact.name}.')
    return staged


def _install_artifacts(artifacts, checksums):
    """Install verified local wheel files offline; return installed package records."""
    if not artifacts:
        raise ValueError('Pass at least one --artifact wheel.')
    checksums_path = Path(checksums)
    if not checksums_path.is_file():
        raise ValueError(f'Checksums file not found: {checksums_path}.')
    expected_digests = parse_checksums(checksums_path)
    supported_tags = frozenset(sys_tags())
    python_version = '.'.join(map(str, sys.version_info[:3]))

    _require_venv()
    before = snapshot()
    with tempfile.TemporaryDirectory(prefix='livingproof-install-') as temporary:
        work = Path(temporary)
        final = dict(before)
        lines = []
        installed = []
        seen = set()
        for raw_path in artifacts:
            artifact = Path(raw_path)
            if not artifact.is_file():
                raise ValueError(f'Artifact file not found: {artifact}.')
            if artifact.suffix != '.whl':
                raise ValueError(
                    f'Unsupported artifact {artifact.name!r}: only local .whl files are '
                    'supported.'
                )
            try:
                wheel_name, wheel_version, _, wheel_tags = parse_wheel_filename(artifact.name)
            except ValueError as exc:
                raise ValueError(f'Invalid wheel filename {artifact.name!r}: {exc}') from exc
            if wheel_name in seen:
                raise ValueError(f'{wheel_name} is named more than once.')
            seen.add(wheel_name)
            if wheel_tags.isdisjoint(supported_tags):
                raise ValueError(
                    f'Wheel {artifact.name} is not compatible with this Python interpreter.'
                )
            expected_digest = expected_digests.get(artifact.name)
            if expected_digest is None:
                raise ValueError(f'No SHA-256 checksum for {artifact.name} in {checksums_path}.')
            staged = _stage_artifact(artifact, work, expected_digest)
            name, version, requires, requires_python = _read_wheel_metadata(staged)
            if name != wheel_name or Version(version) != wheel_version:
                raise ValueError(
                    f'Wheel {artifact.name} metadata ({name}=={version}) differs from filename.'
                )
            if requires_python and not SpecifierSet(requires_python).contains(
                    python_version, prereleases=True):
                raise ValueError(
                    f'Wheel {artifact.name} requires Python {requires_python}, '
                    f'but this interpreter is {python_version}.'
                )
            final[name] = (version, requires)
            installed.append({
                'name': name,
                'version': version,
                'wheel': artifact.name,
                'sha256': expected_digest,
            })
            lines.append(f'{staged.as_uri()} --hash=sha256:{expected_digest}\n')

        _check_whole_environment(final)
        if snapshot() != before:
            raise ValueError('Installed environment changed during preflight; retry when idle.')
        locked = work / 'selected.txt'
        locked.write_text(''.join(lines), encoding='utf-8')
        pip(['install', '--force-reinstall', '--no-index', '--no-deps', '--only-binary=:all:',
             '--require-hashes', '-r', str(locked)])
    return installed


def install_artifacts(artifacts, checksums):
    """Install verified local wheel files offline; return [(name, installed version), ...]."""
    return [(item['name'], item['version']) for item in _install_artifacts(artifacts, checksums)]


def _verified_plan_records(plan_items, lines, target_names):
    verified = {}
    for line in lines:
        match = re.fullmatch(r'(.+)\s+--hash=sha256:([0-9a-f]{64})\s*', line)
        if not match:
            return None
        filename = unquote(urlsplit(match.group(1)).path.rsplit('/', 1)[-1])
        verified[filename] = match.group(2)
    by_name = {}
    extras = []
    for item in plan_items:
        info = item['metadata']
        name, version = identity(info['name'], info['version'])
        filename = wheel_url(item['download_info']['url'])
        digest = verified.get(filename)
        if digest is None or digest != item['download_info']['archive_info']['hashes']['sha256']:
            return None
        record = {'name': name, 'version': version, 'wheel': filename, 'sha256': digest}
        if name in target_names:
            by_name[name] = record
        else:
            extras.append(record)
    if len(by_name) != len(target_names):
        return None
    return [by_name[name] for name in target_names] + extras


def _install_python(specs, *, require_records=True):
    """Install every spec as one plan; return installed package records."""
    targets = {}
    for spec in specs:
        name, version = parse_spec(spec)
        if name in targets:
            raise ValueError(f'{name} is named more than once. {HINT}')
        targets[name] = version
    if not targets:
        raise ValueError(f'Name at least one package. {HINT}')
    _require_venv()
    before = snapshot()
    with tempfile.TemporaryDirectory(prefix='livingproof-install-') as temporary:
        work = Path(temporary)
        constraints = work / 'constraints.txt'
        constraints.write_text(''.join(f'{n}=={v}\n' for n, (v, _) in sorted(before.items())
                                       if n not in targets))
        # Installed version labels do not establish PyPI origin or wheel bytes.
        target_report = work / 'target.json'
        pip(['install', '--dry-run', '--ignore-installed', '--no-deps',
             '--report', str(target_report), '--only-binary=:all:',
             '--index-url', 'https://pypi.org/simple',
             *(n if v is None else f'{n}=={v}' for n, v in targets.items())])
        target_plan = json.loads(target_report.read_text())
        if target_plan.get('version') != '1' or len(target_plan['install']) != len(targets):
            raise ValueError('PyPI must select exactly one wheel for each named package.')
        target_items = {}
        for item in target_plan['install']:
            info = item['metadata']
            target_name, target_version = identity(info['name'], info['version'])
            wanted = targets.get(target_name, False)
            if (wanted is False or target_name in target_items
                    or (wanted is not None and Version(target_version) != Version(wanted))):
                raise ValueError('PyPI target differs from the requested name/version.')
            wheel_url(item['download_info']['url'])
            target_items[target_name] = item
            # A bare name records the version it resolved to.
            targets[target_name] = target_version
        requirements = [item['download_info']['url'] for item in target_items.values()]
        for item in target_items.values():
            requirements.extend(str(req) for req in
                                active_requirements(item['metadata'].get('requires_dist', ())))
        for n, (_, deps) in before.items():
            if n not in targets:
                requirements.extend(str(req) for req in active_requirements(deps))
        requested = work / 'requested.txt'
        requested.write_text('\n'.join(requirements) + '\n')
        report = work / 'plan.json'
        pip(['install', '--dry-run', '--report', str(report), '--only-binary=:all:',
             '--index-url', 'https://pypi.org/simple', '-c', str(constraints),
             '-r', str(requested)])
        plan = json.loads(report.read_text())
        # Always apply the authenticated targets, even if pip regards the locally
        # installed same-version distribution as satisfied. Keep retained bytes.
        refuse_unnamed_changes(plan['install'], before, targets)
        plan['install'] = [item for item in plan['install']
                           if canonicalize_name(item['metadata']['name']) not in targets
                           and canonicalize_name(item['metadata']['name']) not in before]
        plan['install'].extend(target_items.values())
        lines = stage_plan(plan, before, targets, work)
        records = _verified_plan_records(plan['install'], lines, list(targets))
        if records is None:
            if require_records:
                raise ValueError('Staged wheel provenance does not match the selected plan.')
            records = [{'name': n, 'version': v} for n, v in targets.items()]
        if snapshot() != before:
            raise ValueError('Installed environment changed during preflight; retry when idle.')
        if lines:
            locked = work / 'selected.txt'
            locked.write_text(''.join(lines))
            # No second resolution, index access or source builds at mutation time.
            pip(['install', '--force-reinstall', '--no-index', '--no-deps', '--only-binary=:all:',
                 '--require-hashes', '-r', str(locked)])
    return records


def install_python(specs):
    """Install every spec as one plan; return [(name, installed version), ...]."""
    return [(item['name'], item['version'])
            for item in _install_python(specs, require_records=False)]


def removed_version_option(ctx, _param, value):
    if value:
        raise click.UsageError(f'--version was removed. {HINT}', ctx)


@click.command('install')
@click.argument('specs', nargs=-1, required=False)
@click.option('--artifact', 'artifacts', multiple=True,
              type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help='Local Python wheel (.whl) to install offline. Repeat for multiple wheels; '
                   'requires --checksums.')
@click.option('--checksums', type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help='SHA256SUMS file verifying every --artifact wheel.')
@click.option('--version', is_flag=True, hidden=True, expose_value=False,
              callback=removed_version_option)
@click.option('--json', 'as_json', is_flag=True,
              help='Print the exact installed packages, wheel filenames and SHA-256 digests as JSON.')
@click.pass_context
def install(ctx, specs, artifacts, checksums, as_json):
    """Install exact PyPI wheels or verified local wheel artifacts in this virtualenv.

    Each SPEC is NAME=VERSION (an exact released version, for example
    livingproof-common=1.0.86) or a bare NAME for the latest released version.
    Ranges, wildcards, extras, URLs, paths and == are refused.

    To install local wheel files offline, pass one or more --artifact PATH
    options with --checksums SHA256SUMS instead of positional SPEC arguments.
    All targets are planned together: retained packages are pinned and anything
    that would change an unnamed package fails before installation. Each
    installed package is reported with its exact version, wheel filename and
    SHA-256 digest. Use an idle dedicated venv with pip.
    """
    if artifacts and specs:
        raise click.UsageError('Do not mix package specs with --artifact.', ctx)
    if artifacts and not checksums:
        raise click.UsageError('--artifact requires --checksums.', ctx)
    if checksums and not artifacts:
        raise click.UsageError('--checksums requires --artifact.', ctx)
    if not artifacts and not specs:
        raise click.UsageError(
            'Name at least one package or pass --artifact with --checksums.', ctx
        )
    try:
        installed = (_install_artifacts(artifacts, checksums)
                     if artifacts else _install_python(specs, require_records=as_json))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps({'installed': installed}))
    else:
        for item in installed:
            click.echo(f"Installed {item['name']}={item['version']} in {sys.prefix}.")
