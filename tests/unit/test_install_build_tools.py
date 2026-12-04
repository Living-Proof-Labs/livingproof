# SPDX-License-Identifier: Apache-2.0
"""docker/install-build-tools.sh survives a flapping apt source without hanging (#193).

The script runs against a stub apt-get on PATH. Each stub call reads the next
planned outcome: ok, fail (exit 100, like a 502 on an index) or hang.
"""
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'docker/install-build-tools.sh'

STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
outcome=$(head -n 1 "$STUB_PLAN")
sed -i 1d "$STUB_PLAN"
case "$outcome" in
  fail) echo "E: Failed to fetch InRelease 502 Bad Gateway" >&2; exit 100;;
  hang) exec sleep 60;;
esac
exit 0
"""


def _run(tmp_path, plan, **settings):
    tmp_path.mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    stub = bin_dir / 'apt-get'
    stub.write_text(STUB)
    stub.chmod(0o755)
    sources = tmp_path / 'sources.list.d'
    sources.mkdir()
    (sources / 'ubuntu.sources').write_text('Types: deb\nURIs: http://archive.ubuntu.com/ubuntu/\n')
    (sources / 'ros2.sources').write_text('Types: deb\nURIs: http://packages.ros.org/ros2/ubuntu\n')
    lists = tmp_path / 'lists'
    lists.mkdir()
    (lists / 'stale-index').write_text('')
    (tmp_path / 'plan').write_text(''.join(f'{step}\n' for step in plan))
    env = dict(
        os.environ,
        PATH=f'{bin_dir}:{os.environ["PATH"]}',
        STUB_LOG=str(tmp_path / 'log'),
        STUB_PLAN=str(tmp_path / 'plan'),
        LPL_APT_SOURCES_DIR=str(sources),
        LPL_APT_LISTS_DIR=str(lists),
        LPL_APT_RETRY_DELAY='0',
        **settings,
    )
    env.pop('APT_MIRROR', None)
    started = time.monotonic()
    result = subprocess.run(['sh', str(SCRIPT), 'jq'], env=env, capture_output=True, text=True,
                            timeout=60)
    calls = (tmp_path / 'log').read_text().splitlines() if (tmp_path / 'log').exists() else []
    return result, calls, time.monotonic() - started, lists


def test_failed_index_download_is_retried_and_then_installs(tmp_path):
    result, calls, _, lists = _run(tmp_path, ['fail', 'ok', 'ok'])
    assert result.returncode == 0, result.stderr
    assert [call.split()[-1] if 'update' in call else 'install' for call in calls] == [
        '--error-on=any', '--error-on=any', 'install']
    assert calls[-1].endswith('install -y --no-install-recommends jq')
    assert 'attempt 1 of 3 failed' in result.stderr
    assert not any(lists.iterdir())  # Package lists are not left in the layer.


def test_persistent_outage_fails_clearly_after_the_attempt_limit(tmp_path):
    result, calls, _, _ = _run(tmp_path, ['fail'] * 5)
    assert result.returncode == 100
    assert len(calls) == 3 and all('update --error-on=any' in call for call in calls)
    assert 'apt failed 3 times' in result.stderr
    assert 'http://archive.ubuntu.com/ubuntu/' in result.stdout  # Sources are unchanged.


def test_hung_install_is_cut_off_and_retried(tmp_path):
    result, calls, elapsed, _ = _run(tmp_path, ['ok', 'hang', 'ok', 'ok'],
                                     LPL_APT_INSTALL_TIMEOUT='2')
    assert result.returncode == 0, result.stderr
    assert sum('install' in call for call in calls) == 2
    assert elapsed < 30


def test_hung_update_is_cut_off(tmp_path):
    result, calls, elapsed, _ = _run(tmp_path, ['hang'] * 3, LPL_APT_UPDATE_TIMEOUT='1')
    assert result.returncode == 100
    assert len(calls) == 3
    assert elapsed < 30


def test_only_sources_reads_one_file_and_leaves_the_others_configured(tmp_path):
    """The ROS 2 development stage installs Ubuntu packages without packages.ros.org."""
    result, calls, _, _ = _run(tmp_path, ['ok', 'ok'], APT_ONLY_SOURCES='ubuntu.sources')
    assert result.returncode == 0, result.stderr
    sources = tmp_path / 'sources.list.d'
    for call in calls:
        assert f'-o Dir::Etc::sourcelist={sources}/ubuntu.sources' in call
        part = call.split('-o Dir::Etc::sourceparts=', 1)[1].split()[0]
        assert part != str(sources)
    assert 'packages.ros.org' not in result.stdout
    assert (sources / 'ros2.sources').exists()
    # Without the setting every configured source is read.
    plain, _, _, _ = _run(tmp_path / 'plain', ['ok', 'ok'])
    assert 'packages.ros.org' in plain.stdout
