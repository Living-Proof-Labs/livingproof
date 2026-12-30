# SPDX-License-Identifier: Apache-2.0
"""Docs callers sync their fresh environment once, before rendering."""
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[2]


def dry(*args):
    result = subprocess.run(['task', '--dry', *args], cwd=ROOT, text=True, capture_output=True, check=True)
    return result.stdout + result.stderr


def test_shared_initial_setup_and_normal_setup():
    ordinary = dry('setup')
    docs = dry('docs:test:setup')
    candidate = dry('setup', 'DOCS=true')
    assert ordinary.count('uv sync --locked --inexact --no-python-downloads') == 1
    assert '--group' not in ordinary
    assert docs == candidate
    assert docs.count('uv sync') == 1
    assert '--group docs-test' in docs


def test_candidate_and_stable_callers_do_not_resync_after_rendering():
    candidate = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']['build']
    commands = [step.get('run', '') for step in candidate['steps']]
    initial = "task setup DOCS=${{ matrix.architecture == 'amd64' && 'true' || 'false' }}"
    assert commands.index(initial) < commands.index('task docs')
    after_docs = '\n'.join(commands[commands.index('task docs') + 1:])
    assert 'task docs:test:setup' not in after_docs
    assert 'uv sync' not in after_docs
    stable = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']['stable-manual']
    script = next(step['run'] for step in stable['steps'] if step.get('name') ==
                  'Rebuild the released manual from checked source and tested packages')
    assert script.count('task docs:test:setup') == 1
    assert script.index('task docs:test:setup') < script.index('task docs\n')
    for script in (after_docs, script.split('task docs\n', 1)[1]):
        assert 'uv sync' not in script
        assert 'task setup' not in script
        assert 'task docs:test:setup' not in script
        assert 'task docs:test:browser' in script
        assert 'task test:docs' in script

    assert isinstance(candidate.get('timeout-minutes'), int)
    assert isinstance(stable.get('timeout-minutes'), int)
    for job in (candidate, stable):
        cache_step = next(
            step for step in job['steps']
            if step.get('uses', '').startswith('actions/cache@')
        )
        assert cache_step['with']['path'] == '${{ runner.temp }}/ms-playwright'
        assert '${{ steps.playwright.outputs.version }}' in cache_step['with']['key']

