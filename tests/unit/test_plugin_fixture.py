# SPDX-License-Identifier: Apache-2.0
"""Test-only consumers select emitted metadata, not versioned filenames."""
import importlib.util
from pathlib import Path
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fixture_metadata', ROOT / 'tools/plugin_fixture.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


def wheel(path, version):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('sample.dist-info/METADATA', f'Name: neutral-plugin\nVersion: {version}\n')


def test_versions_and_names_are_read_from_metadata(tmp_path):
    wheel(tmp_path / 'first.whl', '7.0.0')
    wheel(tmp_path / 'second.whl', '12.0.0')
    assert [identity for identity, path in fixture.artifacts(tmp_path, 'wheel')] == [
        ('neutral-plugin', '7.0.0'), ('neutral-plugin', '12.0.0')]


def test_duplicate_version_refused(tmp_path):
    wheel(tmp_path / 'one.whl', '7.0.0')
    wheel(tmp_path / 'two.whl', '7.0.0')
    with pytest.raises(AssertionError):
        fixture.artifacts(tmp_path, 'wheel')


def test_consuming_tasks_prepare_once():
    import subprocess
    for task in ('test:installed', 'test:features', 'smoke', 'integration'):
        result = subprocess.run(['task', '--dry', task], cwd=ROOT, capture_output=True, text=True, check=True)
        assert (result.stdout + result.stderr).count('python tools/build_test_plugin.py') == 1
