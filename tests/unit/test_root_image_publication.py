# SPDX-License-Identifier: Apache-2.0
"""Publish only the root runtime and its tested development environment."""
import os
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _step_script(job_name: str, step_name: str) -> str:
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    for step in jobs[job_name]['steps']:
        if step.get('name') == step_name:
            return step['run']
    raise AssertionError(f'Step {step_name!r} not found in job {job_name!r}')


def _run_step_with_stubs(
    tmp_path: Path,
    script: str,
    *,
    fail_spec: str = '',
):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    docker_log = tmp_path / 'docker.log'
    sleep_log = tmp_path / 'sleep.log'
    fail_state = tmp_path / 'fail.state'
    fail_state.write_text(fail_spec)

    docker_stub = bin_dir / 'docker'
    docker_stub.write_text(
        '#!/usr/bin/env python3\n'
        'import os, sys\n'
        'args = sys.argv[1:]\n'
        'with open(os.environ["STUB_DOCKER_LOG"], "a") as f:\n'
        '    f.write(" ".join(args) + "\\n")\n'
        'if args[:2] == ["manifest", "push"]:\n'
        '    target = args[2]\n'
        'elif args[:1] == ["push"]:\n'
        '    target = args[1]\n'
        'else:\n'
        '    sys.exit(0)\n'
        'state_path = os.environ["STUB_FAIL_STATE"]\n'
        'lines = [line for line in open(state_path).read().splitlines() if line]\n'
        'remaining = []\n'
        'fail_rc = None\n'
        'for line in lines:\n'
        '    if fail_rc is None and (line == "*" or line in target):\n'
        '        fail_rc = 1\n'
        '        continue\n'
        '    remaining.append(line)\n'
        'with open(state_path, "w") as f:\n'
        '    f.write("\\n".join(remaining) + ("\\n" if remaining else ""))\n'
        'if fail_rc is not None:\n'
        '    sys.stderr.write("unknown blob\\n")\n'
        '    sys.exit(fail_rc)\n'
    )
    docker_stub.chmod(0o755)

    sleep_stub = bin_dir / 'sleep'
    sleep_stub.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$1" >> "$STUB_SLEEP_LOG"\n'
    )
    sleep_stub.chmod(0o755)

    env = {
        **os.environ,
        'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
        'VERSION': '1.2.3',
        'GH_TOKEN': 'test-token',
        'GITHUB_ACTOR': 'tester',
        'STUB_DOCKER_LOG': str(docker_log),
        'STUB_SLEEP_LOG': str(sleep_log),
        'STUB_FAIL_STATE': str(fail_state),
    }
    result = subprocess.run(
        ['bash', '-c', script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    docker_calls = docker_log.read_text().splitlines() if docker_log.exists() else []
    sleeps = sleep_log.read_text().splitlines() if sleep_log.exists() else []
    return result, docker_calls, sleeps


@pytest.mark.parametrize('arch', ['amd64', 'arm64'])
def test_publication_plan_pushes_root_and_development(arch):
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    registry = jobs['registry']
    assert arch in [row['architecture'] for row in registry['strategy']['matrix']['include']]
    script = '\n'.join(s.get('run', '') for s in registry['steps'])
    script = script.replace('${{ matrix.architecture }}', arch)
    pushes = [line.strip() for line in script.splitlines() if 'docker push ' in line]
    assert pushes == [
        f'retry_push docker push "ghcr.io/living-proof-labs/livingproof:$VERSION-{arch}"',
        f'retry_push docker push "ghcr.io/living-proof-labs/livingproof:$VERSION-development-{arch}"',
    ]
    manifest = '\n'.join(s.get('run', '') for s in jobs['manifest']['steps'])
    assert 'docker manifest create "$image:$VERSION" "$image:$VERSION-amd64" "$image:$VERSION-arm64"' in manifest
    assert 'retry_push docker manifest push "$image:$VERSION"' in manifest
    assert 'retry_push docker manifest push "$image:$VERSION-development"' in manifest
    assert '-reporting' not in script + manifest
    assert 'delete' not in script + manifest


def test_registry_push_succeeds_without_sleep_on_first_attempt(tmp_path):
    script = _step_script('registry', 'Publish exact saved images using existing workflow token')
    script = script.replace('${{ matrix.architecture }}', 'amd64').replace('${{ github.token }}', 'test-token')
    result, docker_calls, sleeps = _run_step_with_stubs(tmp_path, script)
    assert result.returncode == 0, result.stderr
    assert sleeps == []
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-amd64') == 1
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-development-amd64') == 1
    assert docker_calls[-1] == 'logout ghcr.io'


def test_registry_push_retries_transient_errors_and_logs_out(tmp_path):
    script = _step_script('registry', 'Publish exact saved images using existing workflow token')
    script = script.replace('${{ matrix.architecture }}', 'amd64').replace('${{ github.token }}', 'test-token')
    # Fail twice on the first image push, succeed on the 3rd; fail once on development push.
    result, docker_calls, sleeps = _run_step_with_stubs(
        tmp_path,
        script,
        fail_spec=':1.2.3-amd64\n:1.2.3-amd64\n:1.2.3-development-amd64\n',
    )
    assert result.returncode == 0, result.stderr
    assert sleeps == ['10', '20', '10']
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-amd64') == 3
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-development-amd64') == 2
    assert docker_calls[-1] == 'logout ghcr.io'


def test_registry_push_stops_after_three_failures_and_still_logs_out(tmp_path):
    script = _step_script('registry', 'Publish exact saved images using existing workflow token')
    script = script.replace('${{ matrix.architecture }}', 'arm64').replace('${{ github.token }}', 'test-token')
    result, docker_calls, sleeps = _run_step_with_stubs(
        tmp_path,
        script,
        fail_spec='*\n*\n*\n',
    )
    assert result.returncode == 1
    assert sleeps == ['10', '20']
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-arm64') == 3
    assert docker_calls.count('push ghcr.io/living-proof-labs/livingproof:1.2.3-development-arm64') == 0
    assert docker_calls[-1] == 'logout ghcr.io'


def test_manifest_push_retries_transient_errors_and_logs_out(tmp_path):
    script = _step_script('manifest', 'Publish versioned native manifests')
    result, docker_calls, sleeps = _run_step_with_stubs(
        tmp_path,
        script,
        fail_spec=':1.2.3\n:1.2.3-development\n',
    )
    assert result.returncode == 0, result.stderr
    assert sleeps == ['10', '10']
    assert docker_calls.count('manifest push ghcr.io/living-proof-labs/livingproof:1.2.3') == 2
    assert docker_calls.count('manifest push ghcr.io/living-proof-labs/livingproof:1.2.3-development') == 2
    assert docker_calls[-1] == 'logout ghcr.io'


def test_manifest_push_stops_after_three_failures_and_still_logs_out(tmp_path):
    script = _step_script('manifest', 'Publish versioned native manifests')
    result, docker_calls, sleeps = _run_step_with_stubs(
        tmp_path,
        script,
        fail_spec='*\n*\n*\n',
    )
    assert result.returncode == 1
    assert sleeps == ['10', '20']
    assert docker_calls.count('manifest push ghcr.io/living-proof-labs/livingproof:1.2.3') == 3
    assert docker_calls.count('manifest push ghcr.io/living-proof-labs/livingproof:1.2.3-development') == 0
    assert docker_calls[-1] == 'logout ghcr.io'
