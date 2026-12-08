"""Stage the locked Common wheel and its immutable release's verified Debian asset."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tomllib
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'Living-Proof-Labs/livingproof-common'


def selection(root=ROOT):
    project = tomllib.loads((root / 'pyproject.toml').read_text())
    lock = tomllib.loads((root / 'uv.lock').read_text())
    common, = [p for p in lock['package'] if p['name'] == 'livingproof-common']
    version = common['version']
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
        raise ValueError('Common must resolve to a stable release')
    wheel, = common['wheels']
    name = f'livingproof_common-{version}-py3-none-any.whl'
    base = f'https://github.com/{REPOSITORY}/releases/download/v{version}/'
    url = urlsplit(wheel['url'])
    if (common['source'] != {'registry': 'https://pypi.org/simple'}
            or 'livingproof-common' in project.get('tool', {}).get('uv', {}).get('sources', {})
            or (url.scheme, url.netloc) != ('https', 'files.pythonhosted.org')
            or not url.path.startswith('/packages/')
            or url.path.rsplit('/', 1)[-1] != name or url.query or url.fragment
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', wheel['hash'])):
        raise ValueError('Common must use the exact wheel locked from public PyPI')
    return {'version': version, 'base': base, 'wheel': name, 'wheel_url': wheel['url'],
            'hash': wheel['hash'].removeprefix('sha256:'),
            'deb': f'python3-livingproof-common_{version}_all.deb'}


def read(url):
    if url.startswith(f'https://api.github.com/repos/{REPOSITORY}/releases/tags/'):
        # Existing helper scopes the optional token to API metadata and refuses redirects.
        from livingproof.plugin_management import request
        return request(url)
    with urlopen(url, timeout=60) as response:
        return response.read()


def deb_checksum(chosen):
    version, base, name = chosen['version'], chosen['base'], chosen['deb']
    release = json.loads(read(f'https://api.github.com/repos/{REPOSITORY}/releases/tags/v{version}'))
    if (release.get('immutable') is not True or release.get('draft') is not False
            or release.get('prerelease') is not False or release.get('tag_name') != f'v{version}'):
        raise ValueError('Common assets require the exact immutable stable release')

    def digest(filename):
        asset, = [a for a in release['assets'] if a['name'] == filename]
        value = asset.get('digest', '')
        if (asset.get('browser_download_url') != base + filename
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', value)):
            raise ValueError('Missing authentic release asset identity')
        return value.removeprefix('sha256:')

    sums = read(base + 'SHA256SUMS')
    if hashlib.sha256(sums).hexdigest() != digest('SHA256SUMS'):
        raise ValueError('Common release checksum-file digest mismatch')
    expected, = [line.split()[0] for line in sums.decode().splitlines()
                 if len(line.split()) == 2 and line.split()[1] == name]
    if expected != digest(name):
        raise ValueError('Common Debian asset and upstream checksums disagree')
    return expected


def fetch(destination, root=ROOT, artifacts=('wheel',)):
    if not artifacts or any(kind not in ('wheel', 'deb') for kind in artifacts):
        raise ValueError('Expected wheel or deb artifacts')
    chosen = selection(root)
    destination = Path(destination)
    verified = {}
    for kind in artifacts:
        name = chosen[kind]
        if kind == 'wheel':
            url, expected = chosen['wheel_url'], chosen['hash']
        else:
            url, expected = chosen['base'] + name, deb_checksum(chosen)
        target = destination / name
        content = target.read_bytes() if target.exists() else read(url)
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError('Common library release checksum mismatch: ' + name)
        verified[name] = content
    destination.mkdir(parents=True, exist_ok=True)
    for name, content in verified.items():
        (destination / name).write_bytes(content)


def stage_build(destination, root=ROOT):
    """Bind the isolated workspace build to the already checked Common wheel."""
    destination = Path(destination).absolute()
    fetch(destination, root)
    wheel = destination / selection(root)['wheel']
    constraints = destination / 'common-build-constraints.txt'
    constraints.write_text(f'livingproof-common @ {wheel.as_uri()}\n')


if __name__ == '__main__':
    if sys.argv[1:] == ['--names']:
        chosen = selection()
        print(chosen['wheel'])
        print(chosen['deb'])
    elif sys.argv[1:] == ['--build']:
        stage_build(ROOT / 'dist')
    elif sys.argv[1:] == ['--deb']:
        fetch(ROOT / 'dist', artifacts=('deb',))
    elif sys.argv[1:] == ['--all']:
        fetch(ROOT / 'dist', artifacts=('wheel', 'deb'))
    elif sys.argv[1:]:
        raise SystemExit('Expected --names, --build, --deb, --all or no arguments')
    else:
        fetch(ROOT / 'dist')
