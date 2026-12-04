# SPDX-License-Identifier: Apache-2.0
"""Helpers for checking release archives inside the released development image.

``image`` prints the digest-pinned development image that .devcontainer names, after
refusing anything that is not a released, digest-pinned Living Proof development image.
``check VERSION`` runs inside a fresh environment (``python -I``) and proves that the
``livingproof`` it imports is the archive installed there, not a copy bundled in the image.
"""

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RELEASED_DEVELOPMENT_IMAGE = re.compile(
    r'ghcr\.io/living-proof-labs/livingproof:[0-9]+\.[0-9]+\.[0-9]+-development@sha256:[0-9a-f]{64}'
)


def released_image(config_text):
    image = json.loads(config_text).get('image')
    if not isinstance(image, str) or not RELEASED_DEVELOPMENT_IMAGE.fullmatch(image):
        raise ValueError('Expected a digest-pinned released Living Proof development image')
    return image


def require_inside(module_file, prefix):
    """Return the module path, or refuse one that is not inside the environment prefix."""
    module = Path(module_file).resolve()
    environment = Path(prefix).resolve()
    if not module.is_relative_to(environment):
        raise SystemExit(f'{module} is not inside the environment {environment}')
    return module


def check(version):
    import importlib.metadata

    import livingproof

    installed = importlib.metadata.version('livingproof')
    if installed != version:
        raise SystemExit(f'installed livingproof {installed}, expected {version}')
    module = require_inside(livingproof.__file__, sys.prefix)
    print(f'installed livingproof {installed} from {module}')


if __name__ == '__main__':
    if sys.argv[1:] == ['image']:
        print(released_image((ROOT / '.devcontainer/devcontainer.json').read_text()))
    elif len(sys.argv) == 3 and sys.argv[1] == 'check':
        check(sys.argv[2])
    else:
        raise SystemExit('usage: installed_archive.py image | check VERSION')
