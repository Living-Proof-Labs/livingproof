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
        records = []
        for arch in ('amd64', 'arm64'):
            if (inputs / f'debian-sha256-{arch}').read_text() != expected:
                return []
            for suffix in ('json', 'md'):
                report = inputs / f'debian-compatibility-{arch}.{suffix}'
                if not report.is_file() or not report.stat().st_size:
                    return []
                records.append(report)
    except (OSError, UnicodeError):
        return []
    return [candidate, *records]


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
        proven = verified_debian(Path(debian_input), name)
        if proven:
            # Never select Debian files from the required input or a broad publication glob.
            try:
                for source in proven:
                    shutil.copyfile(source, directory / source.name)
            except OSError:
                proven = []
            else:
                assets.extend(directory / source.name for source in proven)
        if not proven:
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
