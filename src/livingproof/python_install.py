# SPDX-License-Identifier: Apache-2.0
"""Explicit PyPI wheel installation in the running interpreter's virtualenv."""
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

import click
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version


def identity(name, version):
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name):
        raise ValueError("Use a distribution name, not a URL, path, extra or option.")
    return canonicalize_name(name), str(Version(version))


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


def pip(args):
    # Disable every pip configuration source, including site/global extra indexes.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('PIP_', 'PYTHON'))}
    env['PIP_CONFIG_FILE'] = os.devnull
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


def stage_plan(report, before, target, version, directory):
    if report.get('version') != '1':
        raise ValueError('Unsupported pip report format.')
    final = dict(before)
    selected = []
    seen = set()
    for item in report['install']:
        info = item['metadata']
        name, value = identity(info['name'], info['version'])
        if name in seen or (name != target and name in before and before[name][0] != value):
            raise ValueError('Plan would change a retained package or contains duplicates.')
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
    if target not in seen or Version(final[target][0]) != Version(version):
        raise ValueError('Plan does not install the exact requested version.')
    # Check the entire resulting environment, including the retained root and
    # reverse dependencies. pip remains responsible for dependency resolution.
    for name, (_, requirements) in final.items():
        for req in active_requirements(requirements):
            installed = final.get(canonicalize_name(req.name))
            if not installed or not req.specifier.contains(installed[0], prereleases=True):
                raise ValueError(f'Plan conflicts with {name}: requires {req}.')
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


def install_python(name, version):
    name, version = identity(name, version)
    if sys.prefix == sys.base_prefix or site.ENABLE_USER_SITE:
        raise ValueError('Use a dedicated virtualenv running Living Proof with pip installed.')
    config = Path(sys.prefix) / 'pyvenv.cfg'
    if not config.is_file() or re.search(r'include-system-site-packages\s*=\s*true',
                                       config.read_text(), re.I):
        raise ValueError('System-site-package environments are unsupported; use a dedicated venv.')
    before = snapshot()
    with tempfile.TemporaryDirectory(prefix='livingproof-install-') as temporary:
        work = Path(temporary)
        constraints = work / 'constraints.txt'
        constraints.write_text(''.join(f'{n}=={v}\n' for n, (v, _) in sorted(before.items())
                                       if n != name))
        # Installed version labels do not establish PyPI origin or wheel bytes.
        target_report = work / 'target.json'
        pip(['install', '--dry-run', '--ignore-installed', '--no-deps',
             '--report', str(target_report), '--only-binary=:all:',
             '--index-url', 'https://pypi.org/simple', f'{name}=={version}'])
        target_plan = json.loads(target_report.read_text())
        if target_plan.get('version') != '1' or len(target_plan['install']) != 1:
            raise ValueError('PyPI must select exactly one target wheel.')
        target_item = target_plan['install'][0]
        info = target_item['metadata']
        target_name, target_version = identity(info['name'], info['version'])
        if target_name != name or Version(target_version) != Version(version):
            raise ValueError('PyPI target differs from the requested name/version.')
        target_url = target_item['download_info']['url']
        wheel_url(target_url)
        requirements = [target_url]
        requirements.extend(str(req) for req in active_requirements(info.get('requires_dist', ())))
        for n, (_, deps) in before.items():
            if n != name:
                requirements.extend(str(req) for req in active_requirements(deps))
        requested = work / 'requested.txt'
        requested.write_text('\n'.join(requirements) + '\n')
        report = work / 'plan.json'
        pip(['install', '--dry-run', '--report', str(report), '--only-binary=:all:',
             '--index-url', 'https://pypi.org/simple', '-c', str(constraints),
             '-r', str(requested)])
        plan = json.loads(report.read_text())
        # Always apply the authenticated target, even if pip regards the locally
        # installed same-version distribution as satisfied. Keep retained bytes.
        for item in plan['install']:
            retained, proposed = identity(item['metadata']['name'], item['metadata']['version'])
            if retained != name and retained in before and proposed != before[retained][0]:
                raise ValueError('Plan would change a retained package.')
        plan['install'] = [item for item in plan['install']
                           if canonicalize_name(item['metadata']['name']) != name
                           and canonicalize_name(item['metadata']['name']) not in before]
        plan['install'].append(target_item)
        lines = stage_plan(plan, before, name, version, work)
        if snapshot() != before:
            raise ValueError('Installed environment changed during preflight; retry when idle.')
        if lines:
            locked = work / 'selected.txt'
            locked.write_text(''.join(lines))
            # No second resolution, index access or source builds at mutation time.
            pip(['install', '--force-reinstall', '--no-index', '--no-deps', '--only-binary=:all:',
                 '--require-hashes', '-r', str(locked)])
    click.echo(f'Installed {name}=={version} in {sys.prefix}.')


@click.command('install')
@click.argument('package')
@click.option('--version', required=True, help='Exact PEP 440 version, for example 1.2.3.')
def install(package, version):
    """Install an exact PyPI wheel in this Python virtualenv.

    Libraries need no registration. Installed capability entry points are discovered
    automatically. Retained packages are pinned during preflight; incompatible
    requests fail before installation. Use an idle dedicated venv with pip.
    """
    try:
        install_python(package, version)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
