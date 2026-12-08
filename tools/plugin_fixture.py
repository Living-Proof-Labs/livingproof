# SPDX-License-Identifier: Apache-2.0
"""Read emitted test package metadata; no fixture filename/version assumptions."""
from email.parser import BytesParser
from pathlib import Path
import subprocess
import sys
import zipfile


def metadata(path, kind):
    if kind == 'wheel':
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.endswith('.dist-info/METADATA')]
            name, = names
            fields = BytesParser().parsebytes(archive.read(name))
            return fields['Name'], fields['Version']
    fields = subprocess.check_output(['dpkg-deb', '--field', str(path), 'Package', 'Version'], text=True)
    values = dict(line.split(': ', 1) for line in fields.splitlines())
    return values['Package'], values['Version']


def artifacts(directory, kind):
    from packaging.version import Version
    suffix = {'wheel': '*.whl', 'deb': '*.deb'}[kind]
    rows = [(metadata(path, kind), path) for path in Path(directory).glob(suffix)]
    assert len(rows) == 2, 'Expected exactly two fixture packages'
    assert len({name for (name, version), path in rows}) == 1
    assert len({version for (name, version), path in rows}) == 2
    return sorted(rows, key=lambda row: Version(row[0][1]))


if __name__ == '__main__':
    kind, directory = sys.argv[1:]
    print(artifacts(directory, kind)[0][1])
