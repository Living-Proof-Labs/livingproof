# SPDX-License-Identifier: Apache-2.0
"""Keep a development-container pin bump from cutting a release (#204).

Each release publishes a new development image, and Renovate then bumps the image pin in
`.devcontainer/devcontainer.json`. That bump changes nothing a consumer installs, but the
shared semantic-release policy cut a patch release for it, which published another image, and
so on. The moving main also made the current-main guard skip the Pages deploy every time.
"""

import json
import os
import re
import subprocess
from pathlib import Path

DEVCONTAINER = ".devcontainer/devcontainer.json"
IMAGE = re.compile(
    r"ghcr\.io/living-proof-labs/livingproof:[0-9]+\.[0-9]+\.[0-9]+-development@sha256:[0-9a-f]{64}"
)


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def pin_only(before, after):
    """True only when the two devcontainer files differ in nothing but the image pin."""
    try:
        old, new = json.loads(before), json.loads(after)
        images = (old.pop("image"), new.pop("image"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return all(IMAGE.fullmatch(image) for image in images) and old == new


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
            if paths != [DEVCONTAINER]:
                result["reason"] = "Unreleased changes extend beyond the devcontainer image pin."
                return result
            before = git("show", f"{parent}:{DEVCONTAINER}", cwd=cwd)
            after = git("show", f"{commit}:{DEVCONTAINER}", cwd=cwd)
            if not pin_only(before, after):
                result["reason"] = "The devcontainer change is more than the image pin."
                return result
        result.update(release_needed=False, reason="Only the devcontainer image pin changed.")
    except subprocess.CalledProcessError:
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
