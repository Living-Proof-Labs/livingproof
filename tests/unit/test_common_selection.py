# SPDX-License-Identifier: Apache-2.0
"""The independently checked packaging assets agree with the standard uv lock."""
import runpy
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_staged_common_matches_locked_source_and_debian_contract():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert 'livingproof-common' in project['project']['dependencies']
    lock = tomllib.loads((ROOT / 'uv.lock').read_text())
    common, = [p for p in lock['package'] if p['name'] == 'livingproof-common']
    wheel, = common['wheels']
    fetch = runpy.run_path(str(ROOT / 'tools/fetch_common.py'))
    name = wheel['url'].rsplit('/', 1)[1]
    assert fetch['BASE'] + name == project['tool']['uv']['sources']['livingproof-common']['url']
    assert wheel['hash'] == 'sha256:' + fetch['FILES'][name]
    version = common['version']
    assert name == f'livingproof_common-{version}-py3-none-any.whl'
    assert f'dist/{name}' in (ROOT / 'tools/distributions.py').read_text()
    assert f'python3-livingproof-common (= {version})' in (ROOT / 'tools/debian.py').read_text()
    assert f'python3-livingproof-common_{version}_all.deb' in fetch['FILES']
    assert 'livingproof-common' in project['build-system']['requires']
    assert 'uv build --no-sources' not in (ROOT / 'Taskfile.yml').read_text()
