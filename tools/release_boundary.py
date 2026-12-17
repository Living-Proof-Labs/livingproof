# SPDX-License-Identifier: Apache-2.0
"""Keep pin-only updates of this repository's own images from cutting another release.

A release publishes both runtime and development images. Updating references to those
already-published images should not trigger an endless series of image releases.
"""

import json
import os
import re
import subprocess
from pathlib import Path

DEVCONTAINER = ".devcontainer/devcontainer.json"
SYSTEM_TEST = ".github/actions/system-test/system_test.py"
IMAGE = re.compile(
    r"ghcr\.io/living-proof-labs/livingproof:[0-9]+\.[0-9]+\.[0-9]+-development@sha256:[0-9a-f]{64}"
)

RUNTIME_IMAGE = re.compile(
    r'^DEFAULT_IMAGE_REF = \(\n'
    r'    "ghcr\.io/living-proof-labs/livingproof:(?P<tag>[0-9]+\.[0-9]+\.[0-9]+)"\n'
    r'    "@sha256:(?P<digest>[0-9a-f]{64})"\n'
    r'\)$',
    re.MULTILINE,
)


def git(*args, cwd=None, strip=True):
    output = subprocess.check_output(["git", *args], cwd=cwd).decode("utf-8")
    return output.strip() if strip else output


def pin_only(before, after):
    """True only when the two devcontainer files differ in nothing but the image pin."""
    try:
        old, new = json.loads(before), json.loads(after)
        images = (old.pop("image"), new.pop("image"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return all(IMAGE.fullmatch(image) for image in images) and old == new


def runtime_pin_only(before, after):
    """Allow only the paired tag and digest update in the canonical default reference."""
    old_pins = list(RUNTIME_IMAGE.finditer(before))
    new_pins = list(RUNTIME_IMAGE.finditer(after))
    if len(old_pins) != 1 or len(new_pins) != 1:
        return False
    old, new = old_pins[0], new_pins[0]
    return (
        old["tag"] != new["tag"]
        and old["digest"] != new["digest"]
        and before[:old.start()] == after[:new.start()]
        and before[old.end():] == after[new.end():]
    )


def classify(head="HEAD", cwd=None):
    """Return the decision; any uncertainty keeps the normal release handling."""
    result = {"head": head, "release_needed": True}
    try:
        result["head"] = git("rev-parse", head, cwd=cwd)
        base = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", head, cwd=cwd)
        result["base"] = base
        # First-parent edges carry each merged PR's whole delta; every one must be a pin bump.
        commits = git("rev-list", "--first-parent", f"{base}..{head}", cwd=cwd).splitlines()
        result["commits"] = commits
        if not commits:
            result["reason"] = "No unreleased commits; retain semantic-release's no-op decision."
            return result
        for commit in commits:
            parent = git("rev-parse", f"{commit}^1", cwd=cwd)
            paths = git("diff", "--name-only", parent, commit, cwd=cwd).splitlines()
            if paths == [DEVCONTAINER]:
                before = git("show", f"{parent}:{DEVCONTAINER}", cwd=cwd)
                after = git("show", f"{commit}:{DEVCONTAINER}", cwd=cwd)
                if pin_only(before, after):
                    continue
            elif paths == [SYSTEM_TEST] and not git("diff", "--summary", parent, commit, cwd=cwd):
                before = git("show", f"{parent}:{SYSTEM_TEST}", cwd=cwd, strip=False)
                after = git("show", f"{commit}:{SYSTEM_TEST}", cwd=cwd, strip=False)
                if runtime_pin_only(before, after):
                    continue
            result["reason"] = "Unreleased changes extend beyond a supported image pin."
            return result
        result.update(release_needed=False, reason="Only supported image pins changed.")
    except (subprocess.CalledProcessError, UnicodeError):
        result["reason"] = "History unavailable; retain normal release handling."
    return result


if __name__ == "__main__":
    result = classify()
    print(json.dumps(result, indent=2))
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a") as stream:
            stream.write(f"release-needed={str(result['release_needed']).lower()}\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as stream:
            stream.write("## Release boundary\n```json\n")
            stream.write(json.dumps(result, indent=2) + "\n```\n")
