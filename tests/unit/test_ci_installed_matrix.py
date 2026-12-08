# SPDX-License-Identifier: Apache-2.0
"""Keep exhaustive installed evidence on clean consumers, not build hosts."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_installed_suite_runs_once_per_architecture_before_publication():
    workflow = (ROOT / '.github/workflows/packages.yml').read_text()
    build, consume = workflow.split('  consume:\n', 1)
    assert 'task test:installed' not in build
    assert 'tools/compatibility_summary.py' not in build
    assert 'docker load -i "dist/image-${ARCH}.tar"' in build
    smoke = build.split('- name: Smoke the candidate CLI offline', 1)[1]
    assert smoke.count('--network none') == 2
    assert 'm.version("livingproof") == os.environ["EXPECTED_VERSION"]' in build
    assert 'sha256sum "${assets[@]}" > "SHA256SUMS-${ARCH}"' in build
    assert consume.count('task test:installed') == 1
    assert 'sha256sum -c "SHA256SUMS-${ARCH}"' in consume
    assert 'tools/compatibility_summary.py' in consume
    assert 'dist/compatibility-*.json' in consume
    assert 'dist/SHA256SUMS-*' in consume
    assert 'architecture: amd64' in consume and 'architecture: arm64' in consume
    release = (ROOT / '.github/workflows/verify.yml').read_text()
    assert 'REGISTRY_IMAGES: "true"' in release or "REGISTRY_IMAGES: 'true'" in release
    assert 'task test:installed' in release
