# SPDX-License-Identifier: Apache-2.0
"""Execute the workflow's real freshness gate with an isolated remote-ref stub."""
import os
from pathlib import Path
import re
import subprocess
import textwrap

import yaml

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / '.github/workflows/verify.yml'
CURRENT = 'a' * 40
OLD = 'b' * 40


def documentation_job():
    return WORKFLOW.read_text().split('  documentation:\n', 1)[1].split('  release-boundary:\n', 1)[0]


TAG = 'v4.8.2'
URL = 'https://github.com/Living-Proof-Labs/livingproof.git'


def tags(*rows):
    return '\n'.join(f'{sha}\trefs/tags/{name}' for sha, name in rows)


@pytest.mark.parametrize('remote,exit_code,manual_tag,expected', [
    # This run's tag is the latest release at this commit: publish.
    (tags((OLD, 'v4.8.1'), (CURRENT, TAG)), 0, TAG, 'true'),
    # Semantic version order, not text order, picks the latest.
    (tags((OLD, 'v4.8.9'), (CURRENT, 'v4.8.10')), 0, 'v4.8.10', 'true'),
    # Annotated tags: the peeled commit is the one compared.
    (tags(('c' * 40, TAG), (CURRENT, TAG + '^{}')), 0, TAG, 'true'),
    # Pre-release tags never count as the latest release.
    (tags((CURRENT, TAG), (OLD, 'v4.9.0-rc.1')), 0, TAG, 'true'),
    # A newer release exists: this run is stale.
    (tags((CURRENT, TAG), (OLD, 'v4.8.3')), 0, TAG, 'false'),
    # The tag moved to another commit: this run is stale.
    (tags((OLD, TAG)), 0, TAG, 'false'),
    # Lookup failures and unknown tags never authorize publication.
    ('', 2, TAG, None),
    ('', 0, TAG, None),
    ('not-a-sha\trefs/tags/v4.8.2', 0, TAG, None),
    (tags((CURRENT, TAG)), 128, TAG, None),
    (tags((CURRENT, 'v4.8.1')), 0, TAG, None),
    (tags((CURRENT, TAG)), 0, '', None),
    (tags((CURRENT, TAG)), 0, 'main', None),
])
def test_publishes_only_the_latest_release(tmp_path, remote, exit_code, manual_tag, expected):
    job = yaml.safe_load(WORKFLOW.read_text())['jobs']['documentation']
    script = next(step['run'] for step in job['steps'] if step.get('id') == 'freshness')
    git = tmp_path / 'git'
    git.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$GIT_ARGS"\n'
                   'printf "%s\\n" "$REMOTE_REF"\nexit "$REMOTE_EXIT"\n')
    git.chmod(0o755)
    output = tmp_path / 'output'
    summary = tmp_path / 'summary'
    args = tmp_path / 'git-args'
    result = subprocess.run(['bash', '-c', textwrap.dedent(script)],
                            capture_output=True, text=True, env={**os.environ,
        'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'GITHUB_SHA': CURRENT, 'GITHUB_REPOSITORY': 'Living-Proof-Labs/livingproof',
        'MANUAL_TAG': manual_tag,
        'GITHUB_OUTPUT': str(output), 'GITHUB_STEP_SUMMARY': str(summary),
        'GIT_ARGS': str(args), 'REMOTE_REF': remote, 'REMOTE_EXIT': str(exit_code)})
    if args.exists():
        assert args.read_text().splitlines() == [
            '-c', 'credential.helper=', 'ls-remote', '--exit-code', '--tags', URL, 'refs/tags/v*']
    if expected is None:
        assert result.returncode != 0
        assert not output.exists()  # Never authorizes publication on lookup failure.
    else:
        assert result.returncode == 0, result.stderr
        assert output.read_text() == f'current={expected}\n'
        if expected == 'false':
            assert 'Skipping stale documentation' in summary.read_text()
        else:
            assert not summary.exists()


def test_a_non_releasing_commit_on_main_does_not_skip_the_latest_release(tmp_path):
    """v4.8.2 regression: main moved to a pin bump (#305) during the run; the manual still ships."""
    job = yaml.safe_load(WORKFLOW.read_text())['jobs']['documentation']
    script = next(step['run'] for step in job['steps'] if step.get('id') == 'freshness')
    assert 'refs/heads/main' not in script
    git = tmp_path / 'git'
    git.write_text('#!/bin/sh\ncase "$*" in *refs/heads/main*) printf "%s\\trefs/heads/main\\n" "$MAIN";; '
                   '*) printf "%s\\n" "$REMOTE_REF";; esac\n')
    git.chmod(0o755)
    output = tmp_path / 'output'
    result = subprocess.run(['bash', '-c', textwrap.dedent(script)], capture_output=True, text=True,
                            env={**os.environ, 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'GITHUB_SHA': CURRENT, 'GITHUB_REPOSITORY': 'Living-Proof-Labs/livingproof', 'MANUAL_TAG': TAG,
        'MAIN': 'd' * 40, 'REMOTE_REF': tags((OLD, 'v4.8.1'), (CURRENT, TAG)),
        'GITHUB_OUTPUT': str(output), 'GITHUB_STEP_SUMMARY': str(tmp_path / 'summary')})
    assert result.returncode == 0, result.stderr
    assert output.read_text() == 'current=true\n'


def test_the_release_tag_reaches_the_deploy_job_from_the_builder():
    jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
    builder = jobs['stable-manual']
    assert builder['outputs']['release-tag'] == '${{ steps.package.outputs.release-tag }}'
    package = next(s for s in builder['steps'] if s.get('id') == 'package')
    assert 'echo "release-tag=$RELEASE_TAG" >> "$GITHUB_OUTPUT"' in package['run']
    assert builder['env']['RELEASE_TAG'] == '${{ needs.release.outputs.git-tag }}'
    assert jobs['documentation']['env']['MANUAL_TAG'] == '${{ needs.stable-manual.outputs.release-tag }}'


def test_every_publication_step_requires_the_latest_release():
    job = documentation_job()
    assert '    concurrency:\n      group: repository-manual-pages\n' in job
    steps = re.split(r'^      - ', job.split('    steps:\n', 1)[1], flags=re.M)[1:]
    freshness = next(i for i, step in enumerate(steps) if 'id: freshness' in step)
    for step in steps[freshness + 1:]:
        assert "if: steps.freshness.outputs.current == 'true'" in step
