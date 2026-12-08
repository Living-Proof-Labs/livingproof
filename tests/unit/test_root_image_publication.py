# SPDX-License-Identifier: Apache-2.0
"""Publish only the root runtime and its tested development environment."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('arch', ['amd64', 'arm64'])
def test_publication_plan_pushes_root_and_development(arch):
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    registry = jobs['registry']
    assert arch in [row['architecture'] for row in registry['strategy']['matrix']['include']]
    script = '\n'.join(s.get('run', '') for s in registry['steps'])
    script = script.replace('${{ matrix.architecture }}', arch)
    pushes = [line.strip() for line in script.splitlines() if 'docker push ' in line]
    assert pushes == [f'docker push "ghcr.io/living-proof-labs/livingproof:$VERSION-{arch}"',
                      f'docker push "ghcr.io/living-proof-labs/livingproof:$VERSION-development-{arch}"']
    manifest = '\n'.join(s.get('run', '') for s in jobs['manifest']['steps'])
    assert 'docker manifest create "$image:$VERSION" "$image:$VERSION-amd64" "$image:$VERSION-arm64"' in manifest
    assert 'docker manifest push "$image:$VERSION"' in manifest
    assert '-reporting' not in script + manifest
    assert 'delete' not in script + manifest
