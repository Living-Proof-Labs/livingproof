# SPDX-License-Identifier: Apache-2.0
"""The GitHub CLI is installed in the development image from its checksummed GitHub release."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def _stage(dockerfile, name):
    marker = f' AS {name}\n'
    rest = dockerfile[dockerfile.index(marker) + len(marker):]
    following = rest.find('\nFROM ')
    return rest if following < 0 else rest[:following]


def test_gh_installs_in_the_development_image_from_its_checksummed_release():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    assert re.search(r'^ARG GH_VERSION=\d+\.\d+\.\d+$', dockerfile, re.MULTILINE)
    development = _stage(dockerfile, 'development')
    assert 'ARG GH_VERSION\n' in development
    assert 'source=docker/install-gh.sh' in development
    assert 'sh /tmp/install-gh.sh' in development
    for stage_name in ('packaging', 'runtime'):
        stage = _stage(dockerfile, stage_name)
        assert 'install-gh.sh' not in stage
        assert 'GH_VERSION' not in stage

    installer = (ROOT / 'docker/install-gh.sh').read_text()
    assert 'https://github.com/cli/cli/releases/download/v${GH_VERSION}/${archive}' in installer
    assert 'https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_checksums.txt' in installer
    assert 'sha256sum -c -' in installer
    assert 'install -m 0755' in installer
    assert '/usr/local/bin/gh' in installer

    renovate = json.loads((ROOT / 'renovate.json').read_text())
    managers = [
        m for m in renovate.get('customManagers', [])
        if m.get('depNameTemplate') == 'cli/cli'
    ]
    assert len(managers) == 1
    assert managers[0]['datasourceTemplate'] == 'github-releases'
    pattern = managers[0]['matchStrings'][0].replace('(?<', '(?P<')
    assert re.search(pattern, dockerfile, re.MULTILINE)
