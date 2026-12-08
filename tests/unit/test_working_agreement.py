# SPDX-License-Identifier: Apache-2.0
"""The shared guidance link stays one consistent release across the docs."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
# collaboration-guidelines v10.0.1 is the first release whose dependency-update
# rule this check follows. Later releases stay valid; an older pin does not.
FLOOR = (10, 0, 1)
ANNOTATED_LINK = re.compile(
    r'<!-- renovate: guidelines -->\r?\n'
    r'\[collaboration-guidelines (v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))\]'
    r'\(https://github\.com/Living-Proof-Labs/collaboration-guidelines/'
    r'blob/(v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))/AGENTS\.md\)'
)
GUIDELINES_URL = re.compile(
    r'https://github\.com/Living-Proof-Labs/collaboration-guidelines/'
    r'(?:blob|tree)/(v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))'
)


def _parts(version):
    major, minor, patch = version[1:].split('.')
    return int(major), int(minor), int(patch)


def _documentation():
    paths = [ROOT / 'AGENTS.md', ROOT / 'README.md', *sorted((ROOT / 'docs').rglob('*.md'))]
    return [(path.relative_to(ROOT).as_posix(), path.read_text()) for path in paths]


def test_shared_guidance_link_is_one_consistent_release():
    agreement = (ROOT / 'AGENTS.md').read_text()
    matches = ANNOTATED_LINK.findall(agreement)
    assert len(matches) == 1
    label, url = matches[0]
    assert label == url
    assert _parts(label) >= FLOOR
    for name, text in _documentation():
        for found in GUIDELINES_URL.findall(text):
            assert found == label, name
