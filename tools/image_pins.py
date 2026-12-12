# SPDX-License-Identifier: Apache-2.0
"""Find livingproof image pins that have fallen behind the release the repository is on.

The system-test action's default image and the devcontainer image are published releases of
this repository, pinned by tag and digest. A release cannot name its own digest, so each pin
trails the newest release by a Renovate update. This reports a pin that trails by a minor or a
major version: those change what the image contains (the 6.0.3 default carried livingproof-robot
1.4.2, which could not install livingproof-sim 3). A patch behind is left to Renovate.
"""

import re
import subprocess
from pathlib import Path

PIN_FILES = (
    ".github/actions/system-test/system_test.py",
    ".devcontainer/devcontainer.json",
)
PIN = re.compile(
    r"ghcr\.io/living-proof-labs/livingproof:(?P<version>\d+\.\d+\.\d+)(?:-development)?"
    r"(?:\"\s+\")?@sha256:[0-9a-f]{64}"
)
RELEASE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def pinned_versions(root):
    """Map each pin file to the livingproof image versions it pins."""
    found = {}
    for name in PIN_FILES:
        versions = [match["version"] for match in PIN.finditer((Path(root) / name).read_text())]
        if not versions:
            raise ValueError(f"{name} pins no livingproof image by tag and digest")
        found[name] = versions
    return found


def latest_release(root, runner=subprocess.run):
    """The newest release tag reachable from HEAD, as a version string, or None without tags."""
    done = runner(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    tag = done.stdout.strip()
    if done.returncode != 0 or not RELEASE_TAG.fullmatch(tag):
        return None
    return tag[1:]


def _minor(version):
    major, minor, _ = version.split(".")
    return int(major), int(minor)


def stale_pins(root, release):
    """Pins whose major.minor is older than the release's, as 'file: version' lines."""
    return [
        f"{name}: {version} is behind release {release}"
        for name, versions in pinned_versions(root).items()
        for version in versions
        if _minor(version) < _minor(release)
    ]
