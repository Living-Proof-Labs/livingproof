# SPDX-License-Identifier: Apache-2.0
"""Verify the exact published Python archives before handing them to PyPI."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from zipfile import ZipFile

from released_manual import published, release_record, wheel_provenance


def release_names(version):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)', version):
        raise ValueError('Enter a stable numeric release version, for example 2.2.6')
    if version == '0.0.0':
        raise ValueError('A published release must not use the candidate version 0.0.0')
    return f'livingproof-{version}-py3-none-any.whl', f'livingproof-{version}.tar.gz'


def verified_checksums(directory, version, record):
    """Authenticate both distributions and their manifest against GitHub's asset digests."""
    names = release_names(version)
    manifest = 'SHA256SUMS'
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('Expected an ordinary release download directory')
    if {entry.name for entry in directory.iterdir()} != {*names, manifest}:
        raise ValueError('Expected only the Living Proof wheel, source archive and SHA256SUMS')

    digests = {}
    for name in (*names, manifest):
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Expected an ordinary release file: {name}')
        matches = [asset for asset in record.get('assets', [])
                   if asset.get('name') == name and asset.get('state') == 'uploaded']
        with path.open('rb') as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
        if len(matches) != 1 or matches[0].get('digest') != f'sha256:{digest}':
            raise ValueError(f'{name} differs from its immutable GitHub release digest')
        digests[name] = digest

    entries = {}
    for line in (directory / manifest).read_text().splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  ([^/\\\s]+)', line)
        if match is None or match[2] in entries:
            raise ValueError('Release checksum manifest has an invalid or duplicate entry')
        entries[match[2]] = match[1]

    if any(entries.get(name) != digests[name] for name in names):
        raise ValueError('The release checksum manifest does not match both Python distributions')
    return ''.join(f'{digests[name]}  {name}\n' for name in names)


def source_provenance(directory, version):
    wheel, sdist = release_names(version)
    path = 'livingproof/_build_provenance.json'
    with ZipFile(directory / wheel) as archive:
        expected = json.loads(archive.read(path))
    with tarfile.open(directory / sdist, 'r:gz') as archive:
        (member,) = [entry for entry in archive.getmembers()
                     if entry.name == f'livingproof-{version}/src/{path}']
        if not member.isfile() or member.size > 65536:
            raise ValueError('Expected one regular source provenance record')
        with archive.extractfile(member) as stream:
            actual = json.load(stream)
    if actual != expected:
        raise ValueError('Source provenance differs from the authenticated wheel')


def main(args):
    version = os.environ['RELEASE_VERSION']
    tag = f'v{version}'
    wheel, sdist = release_names(version)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    record = release_record(tag)
    published(record, version, tag, commit)
    directory = Path(args[0]).absolute()
    if len(args) == 2 and args[1] == '--download':
        subprocess.run(
            ['gh', 'release', 'download', tag, '--repo', os.environ['GITHUB_REPOSITORY'],
             '-p', wheel, '-p', sdist, '-p', 'SHA256SUMS', '-D', str(directory)],
            check=True,
        )
    elif len(args) != 1:
        raise ValueError('Expected a release download directory and optionally --download')
    checksums = verified_checksums(directory, version, record)
    wheel_provenance(directory, version, tag, commit)
    source_provenance(directory, version)
    print(checksums, end='')


if __name__ == '__main__':
    main(sys.argv[1:])
