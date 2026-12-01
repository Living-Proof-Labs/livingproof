# SPDX-License-Identifier: Apache-2.0
"""Build the test-only version pair with the same wheel/Debian packaging tools."""
from pathlib import Path
import shutil
import subprocess
import tempfile

from installer import install
from installer.destinations import SchemeDictionaryDestination
from installer.sources import WheelFile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'artifacts/test-plugin'


def build():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for version in ('1.0.0', '2.0.0'):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            shutil.copytree(ROOT / 'tests/fixtures/plugin', source)
            project = source / 'pyproject.toml'
            project.write_text(project.read_text().replace('version = "1.0.0"', f'version = "{version}"'))
            subprocess.run(['uv', 'build', '--wheel', '--out-dir', str(OUTPUT), str(source)], check=True)
            wheel = OUTPUT / f'livingproof_test_plugin-{version}-py3-none-any.whl'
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
                f'Package: python3-livingproof-test-plugin\nVersion: {version}\n'
                'Architecture: all\nDepends: python3 (>= 3.11), python3-click (>= 8.1)\n'
                'Maintainer: Living Proof Labs\nDescription: Local test-only CLI plugin\n')
            stage.chmod(0o755)
            for path in stage.rglob('*'):
                path.chmod(0o755 if path.is_dir() else 0o644)
            subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(stage),
                            str(OUTPUT / f'python3-livingproof-test-plugin_{version}_all.deb')], check=True)


if __name__ == '__main__':
    build()
