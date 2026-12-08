# SPDX-License-Identifier: Apache-2.0
"""Node in the development image is copied from a pinned upstream image, like Task."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _stage(dockerfile, name):
    marker = f' AS {name}\n'
    rest = dockerfile[dockerfile.index(marker) + len(marker):]
    following = rest.find('\nFROM ')
    return rest if following < 0 else rest[:following]


def test_node_uses_pinned_platform_selected_upstream_image():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    source = next(line for line in dockerfile.splitlines() if line.endswith(' AS node-tools'))
    assert source.startswith('FROM node:24')
    assert '-bookworm-slim@sha256:' in source
    digest = source.split('@sha256:', 1)[1].split()[0]
    assert len(digest) == 64 and all(c in '0123456789abcdef' for c in digest)
    assert '--platform' not in source  # BuildKit selects the target's native architecture.
    development = _stage(dockerfile, 'development')
    assert 'COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node' in development
    assert 'COPY --from=node-tools /usr/local /usr/local' not in dockerfile
    assert 'NODE_VERSION' not in dockerfile
    assert 'nodejs.org' not in dockerfile
    runtime = _stage(dockerfile, 'runtime')
    packaging = _stage(dockerfile, 'packaging')
    assert 'node-tools' not in runtime
    assert 'node-tools' not in packaging


def test_packages_and_registry_prove_node_runs_on_both_architectures():
    packages = (ROOT / '.github/workflows/packages.yml').read_text()
    assert (
        'docker run --rm --network none --entrypoint /usr/local/bin/node '
        '"$LIVINGPROOF_DEVELOPMENT_IMAGE" --version'
    ) in packages
    assert packages.index('task dev:layer') < packages.index('--entrypoint /usr/local/bin/node')
    assert 'ubuntu-24.04-arm' in packages
    anonymous = (ROOT / 'tests/registry/test_anonymous.py').read_text()
    assert 'node --version' in anonymous
