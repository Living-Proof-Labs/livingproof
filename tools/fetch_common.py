"""Stage the locked Common wheel and its immutable release's verified Debian asset."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tomllib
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
    url = base + name
    if (wheel['url'] != url or common['source'] != {'url': url}
            or project['tool']['uv']['sources']['livingproof-common'] != {'url': url}
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', wheel['hash'])):
        raise ValueError('Common project source and locked release wheel must agree')
    return {'version': version, 'base': base, 'wheel': name,
            'hash': wheel['hash'].removeprefix('sha256:'),
            'deb': f'python3-livingproof-common_{version}_all.deb'}


def read(url):
    if url.startswith(f'https://api.github.com/repos/{REPOSITORY}/releases/tags/'):
        # Existing helper scopes the optional token to API metadata and refuses redirects.
        from livingproof.plugin_management import request
        return request(url)
    with urlopen(url, timeout=60) as response:
        return response.read()


def fetch(destination, root=ROOT, artifacts=('wheel',)):
    if not artifacts or any(kind not in ('wheel', 'deb') for kind in artifacts):
        raise ValueError('Expected wheel or deb artifacts')
    chosen = selection(root)
    version, base = chosen['version'], chosen['base']
    release = json.loads(read(f'https://api.github.com/repos/{REPOSITORY}/releases/tags/v{version}'))
    if (release.get('immutable') is not True or release.get('draft') is not False
            or release.get('prerelease') is not False or release.get('tag_name') != f'v{version}'):
        raise ValueError('Common assets require the exact immutable stable release')

    def digest(name):
        asset, = [a for a in release['assets'] if a['name'] == name]
        value = asset.get('digest', '')
        if asset.get('browser_download_url') != base + name or not re.fullmatch(r'sha256:[0-9a-f]{64}', value):
            raise ValueError('Missing authentic release asset identity')
        return value.removeprefix('sha256:')

    sums = read(base + 'SHA256SUMS')
    if hashlib.sha256(sums).hexdigest() != digest('SHA256SUMS'):
        raise ValueError('Common release checksum-file digest mismatch')
    destination = Path(destination)
    verified = {}
    for name in (chosen[kind] for kind in artifacts):
        expected, = [line.split()[0] for line in sums.decode().splitlines()
                     if len(line.split()) == 2 and line.split()[1] == name]
        if expected != digest(name) or (name == chosen['wheel'] and expected != chosen['hash']):
            raise ValueError('Common lock and upstream checksums disagree')
        target = destination / name
        content = target.read_bytes() if target.exists() else read(base + name)
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError('Common library release checksum mismatch: ' + name)
        verified[name] = content
    destination.mkdir(parents=True, exist_ok=True)
    for name, content in verified.items():
        (destination / name).write_bytes(content)


if __name__ == '__main__':
    if sys.argv[1:] == ['--names']:
        chosen = selection()
        print(chosen['wheel'])
        print(chosen['deb'])
    elif sys.argv[1:] == ['--deb']:
        fetch(ROOT / 'dist', artifacts=('deb',))
    elif sys.argv[1:] == ['--all']:
        fetch(ROOT / 'dist', artifacts=('wheel', 'deb'))
    elif sys.argv[1:]:
        raise SystemExit('Expected --names, --deb, --all or no arguments')
    else:
        fetch(ROOT / 'dist')
