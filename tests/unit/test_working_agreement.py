# SPDX-License-Identifier: Apache-2.0
"""The working agreement pins collaboration-guidelines v10.0.1."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
GUIDELINES_VERSION = 'v10.0.1'
RESOLVED_COMMIT = '8a0c1943b554be54a2e865f17bca9e94dac22a62'


def test_agents_md_pins_collaboration_guidelines_v10_0_1():
    text = (ROOT / 'AGENTS.md').read_text()
    link = (
        f'[collaboration-guidelines {GUIDELINES_VERSION}]'
        f'(https://github.com/Living-Proof-Labs/collaboration-guidelines/'
        f'blob/{GUIDELINES_VERSION}/AGENTS.md)'
    )
    assert link in text
    versions = set(re.findall(
        r'https://github\.com/Living-Proof-Labs/collaboration-guidelines/'
        r'(?:blob|tree)/(v\d+\.\d+\.\d+)/',
        text,
    ))
    assert versions == {GUIDELINES_VERSION}
    adoption = re.findall(
        r'Documentation adoption uses (v\d+\.\d+\.\d+) resolved to\n([0-9a-f]{40})',
        text,
    )
    assert adoption == [(GUIDELINES_VERSION, RESOLVED_COMMIT)]
