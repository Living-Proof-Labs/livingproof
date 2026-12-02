# SPDX-License-Identifier: Apache-2.0
"""Readiness is a cheap exact-path gate, separate from release checksums."""
import os
from pathlib import Path
import subprocess

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / '.github/workflows/packages.yml'


def build_steps():
    data = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    return data['jobs']['build']['steps']


@pytest.mark.parametrize(('archive', 'value', 'build_exits', 'ready'), [
    ('image-amd64.tar', b'candidate', 0, True),
    ('image-amd64.tar', b'', 0, False),
    ('image-arm64.tar', b'wrong arch', 0, False),
    (None, b'', 0, False),
    ('image-amd64.tar', b'partial', 1, False),
])
def test_readiness_requires_a_successful_build_and_a_nonempty_exact_archive(
    tmp_path, archive, value, build_exits, ready
):
    step = next(step for step in build_steps() if step.get('id') == 'runtime-image')
    directory = tmp_path / 'dist'
    directory.mkdir()
    if archive:
        (directory / archive).write_bytes(value)
    task = tmp_path / 'task'
    task.write_text(f'#!/bin/sh\ntest "$1" = images && exit {build_exits}\n')
    task.chmod(0o755)
    output = tmp_path / 'outputs'
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}",
               NATIVE_ARCH='amd64', GITHUB_OUTPUT=str(output))
    result = subprocess.run(['bash', '-c', step['run']], cwd=tmp_path, env=env, check=False)
    assert (result.returncode == 0) is ready
    assert output.exists() is ready
    if ready:
        assert output.read_text() == 'ready=true\n'


def test_expensive_hashes_are_only_for_integrity_not_archive_presence():
    steps = build_steps()
    tests = next(step for step in steps if step.get('name') == 'Installed-user acceptance scenarios')
    docs = next(step for step in steps if step.get('name') == 'Build browsable command and scenario documentation')
    assert tests['if'] == docs['if'] == (
        "${{ !cancelled() && steps.runtime-image.outputs.ready == 'true' }}"
    )
    assert "hashFiles('dist/image-*.tar')" not in WORKFLOW.read_text()
    checksum = next(step for step in steps if step.get('name') == 'Checksum built package artifacts')
    assert '"image-${ARCH}.tar"' in checksum['run']
    assert 'sha256sum "${assets[@]}" > "SHA256SUMS-${ARCH}"' in checksum['run']
