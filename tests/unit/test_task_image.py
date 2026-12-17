# SPDX-License-Identifier: Apache-2.0
"""Task is installed from its checksummed GitHub release without the guidelines tooling image."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def _stage(dockerfile, name):
    marker = f' AS {name}\n'
    rest = dockerfile[dockerfile.index(marker) + len(marker):]
    following = rest.find('\nFROM ')
    return rest if following < 0 else rest[:following]


def test_task_installs_from_checksummed_release_without_tooling_image():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    assert ' AS task-tools' not in dockerfile
    assert 'collaboration-guidelines/tooling' not in dockerfile
    assert re.search(r'^ARG TASK_VERSION=\d+\.\d+\.\d+$', dockerfile, re.MULTILINE)
    for stage_name in ('packaging', 'development'):
        stage = _stage(dockerfile, stage_name)
        assert 'ARG TASK_VERSION\n' in stage
        assert 'source=docker/install-task.sh' in stage
        assert 'sh /tmp/install-task.sh' in stage
    runtime = _stage(dockerfile, 'runtime')
    assert 'install-task.sh' not in runtime
    assert 'TASK_VERSION' not in runtime
    assert '/usr/local/bin/task' not in runtime

    installer = (ROOT / 'docker/install-task.sh').read_text()
    assert 'https://github.com/go-task/task/releases/download/v${TASK_VERSION}/task_linux_${arch}.tar.gz' in installer
    assert 'https://github.com/go-task/task/releases/download/v${TASK_VERSION}/task_checksums.txt' in installer
    assert 'sha256sum -c -' in installer
    assert 'install -m 0755 task /usr/local/bin/task' in installer

    renovate = json.loads((ROOT / 'renovate.json').read_text())
    task_managers = [
        m for m in renovate.get('customManagers', [])
        if m.get('depNameTemplate') == 'go-task/task'
    ]
    assert len(task_managers) == 1
    assert task_managers[0]['datasourceTemplate'] == 'github-releases'
    pattern = task_managers[0]['matchStrings'][0].replace('(?<', '(?P<')
    assert re.search(pattern, dockerfile, re.MULTILINE)
