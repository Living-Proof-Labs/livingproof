# SPDX-License-Identifier: Apache-2.0
"""Build the test-only version pair with the same wheel/Debian packaging tools."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib

from plugin_fixture import metadata, artifacts

from installer import install
from installer.destinations import SchemeDictionaryDestination
from installer.sources import WheelFile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'artifacts/test-plugin'


def build(*, debian=False):
    shutil.rmtree(OUTPUT, ignore_errors=True)
    OUTPUT.mkdir(parents=True)
    definition = tomllib.loads((ROOT / 'tests/fixtures/plugin/pyproject.toml').read_text())
    initial = definition['project']['version']
    for version in (initial, definition['tool']['fixture']['next-version']):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            shutil.copytree(ROOT / 'tests/fixtures/plugin', source)
            project = source / 'pyproject.toml'
            project.write_text(project.read_text().replace(f'version = "{initial}"', f'version = "{version}"'))
            subprocess.run(['uv', 'build', '--wheel', '--out-dir', str(OUTPUT), str(source)], check=True)
            wheel, = [p for p in OUTPUT.glob('*.whl') if metadata(p, 'wheel')[1] == version]
            name, emitted_version = metadata(wheel, 'wheel')
            assert (name, emitted_version) == (definition['project']['name'], version)
            if not debian:
                continue
            deb_name = 'python3-' + name
            stage = root / 'deb'
            destination = SchemeDictionaryDestination(
                scheme_dict={'purelib': '/usr/lib/python3/dist-packages',
                             'platlib': '/usr/lib/python3/dist-packages', 'scripts': '/usr/bin',
                             'headers': '/usr/include/test-plugin', 'data': '/usr'},
                interpreter='/usr/bin/python3', script_kind='posix', destdir=str(stage),
                bytecode_optimization_levels=[])
            with WheelFile.open(wheel) as package:
                install(package, destination, additional_metadata={'INSTALLER': b'apt/dpkg\n'})
            control = stage / 'DEBIAN'
            control.mkdir()
            (control / 'control').write_text(
                f'Package: {deb_name}\nVersion: {emitted_version}\n'
                'Architecture: all\nDepends: python3 (>= 3.11), python3-click (>= 8.1)\n'
                'Maintainer: Living Proof Labs\nDescription: Local test-only CLI plugin\n')
            stage.chmod(0o755)
            for path in stage.rglob('*'):
                path.chmod(0o755 if path.is_dir() else 0o644)
            subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(stage),
                            str(OUTPUT / f'{deb_name}_{emitted_version}_all.deb')], check=True)

    wheels = artifacts(OUTPUT, 'wheel')
    if not debian:
        return
    debs = artifacts(OUTPUT, 'deb')
    assert [(n, v) for (n, v), p in debs] == [('python3-' + n, v) for (n, v), p in wheels]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--debian', action='store_true', help='also build Debian test fixtures')
    build(debian=parser.parse_args().debian)
