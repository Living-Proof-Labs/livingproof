# SPDX-License-Identifier: Apache-2.0
"""The release job calls release-action, and image jobs follow that result (#271)."""
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / '.github/workflows/verify.yml'
REMOVED = 'collaboration-guidelines/.github/workflows/' + 'semantic-release.yml'
RELEASE_WORKFLOW = 'Living-Proof-Labs/release-action/.github/workflows/semantic-release.yml'
# assets builds the release images; registry and manifest publish them.
IMAGE_JOBS = ('assets', 'registry', 'manifest')
NO_RELEASE = "needs.release.outputs.draft-created == 'true'"


def jobs():
    return yaml.safe_load(VERIFY.read_text())['jobs']


def _needs(job):
    needs = job.get('needs') or []
    return [needs] if isinstance(needs, str) else list(needs)


def test_removed_guidelines_semantic_release_workflow_is_not_referenced():
    listing = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT)
    hits = []
    for relative in listing.decode().split('\0'):
        if not relative:
            continue
        path = ROOT / relative
        if path.is_file() and REMOVED.encode() in path.read_bytes():
            hits.append(relative)
    assert hits == []


def test_release_job_uses_release_action_semantic_release():
    job = jobs()['release']
    assert job['uses'].split('@', 1)[0] == RELEASE_WORKFLOW
    assert job['with']['draft-release'] is True
    assert job['permissions']['contents'] == 'write'
    assert 'secrets' not in job


def test_image_jobs_need_the_release_job():
    workflow = jobs()
    missing = [name for name in IMAGE_JOBS if 'release' not in _needs(workflow[name])]
    assert missing == []


def test_image_jobs_consume_the_release_version():
    workflow = jobs()
    version = '${{ needs.release.outputs.version }}'
    assert workflow['assets']['with']['version'] == version
    for name in ('registry', 'manifest'):
        assert workflow[name]['env']['VERSION'] == version


def test_image_jobs_skip_when_no_release_is_cut():
    workflow = jobs()
    ungated = [name for name in IMAGE_JOBS if workflow[name].get('if') != NO_RELEASE]
    assert ungated == []


def test_large_package_handoffs_expire_after_one_day():
    workflow = yaml.load(VERIFY.read_text(), Loader=yaml.BaseLoader)
    assert {'pull_request', 'merge_group', 'push'} <= workflow['on'].keys()
    assert 'main' in workflow['on']['push']['branches']
    for name in ('verify', 'assets'):
        assert workflow['jobs'][name]['uses'] == './.github/workflows/packages.yml'

    build = yaml.safe_load((VERIFY.parent / 'packages.yml').read_text())['jobs']['build']
    uploads = {
        step['with']['name']: step['with']
        for step in build['steps']
        if step.get('uses', '').startswith('actions/upload-artifact@')
    }
    assert uploads['packages-${{ inputs.version }}-${{ matrix.architecture }}']['retention-days'] == 1
    assert uploads[
        'package-report-input-${{ inputs.version }}-${{ matrix.architecture }}'
    ]['retention-days'] == 14
