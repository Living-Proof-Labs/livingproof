# SPDX-License-Identifier: Apache-2.0
"""Validate the exact public asset set; include Debian only with dual native proof."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys


def checksum(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def verified_debian(inputs, name):
    candidate = inputs / name
    try:
        expected = f'{checksum(candidate)}  {name}\n'
        if all((inputs / f'debian-sha256-{arch}').read_text() == expected
               for arch in ('amd64', 'arm64')):
            return candidate
    except (OSError, UnicodeError):
        pass
    return None


def assemble(directory, debian_input=None):
    directory = Path(directory)
    package_patterns = ('livingproof-*-py3-none-any.whl', 'livingproof-*.tar.gz')
    packages = []
    for pattern in package_patterns:
        matches = list(directory.glob(pattern))
        if len(matches) != 1:
            raise ValueError(f'Expected exactly one required package: {pattern}')
        packages.extend(matches)
    assets = list(packages)
    for arch in ('amd64', 'arm64'):
        for stem in ('compatibility', 'registry'):
            for suffix in ('json', 'md'):
                path = directory / f'{stem}-{arch}.{suffix}'
                if not path.is_file():
                    raise ValueError(f'Missing {stem} evidence for {arch}')
                assets.append(path)
    if debian_input is not None:
        version = packages[0].name.split('-')[1]
        name = f'livingproof_{version}_all.deb'
        candidate = verified_debian(Path(debian_input), name)
        if candidate is not None:
            # The release directory is downstream of the required Python artifact alone.
            # Never select stray .deb files from that input or use a broad publication glob.
            target = directory / name
            try:
                shutil.copyfile(candidate, target)
            except OSError:
                candidate = None
            else:
                assets.append(target)
        if candidate is None:
            print('::warning::Verified AMD64 and ARM64 Debian proof is incomplete; '
                  'publishing the required Python packages without Debian.', file=sys.stderr)
    assets.sort()
    (directory / 'SHA256SUMS').write_text(''.join(
        f'{checksum(path)}  {path.name}\n' for path in assets
    ))
    return [*assets, directory / 'SHA256SUMS']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--debian-input', type=Path)
    parser.add_argument('--github-output', type=Path)
    options = parser.parse_args()
    files = assemble(options.directory, options.debian_input)
    if options.github_output is not None:
        with options.github_output.open('a') as output:
            output.write('assets=' + ' '.join(map(str, files)) + '\n')
