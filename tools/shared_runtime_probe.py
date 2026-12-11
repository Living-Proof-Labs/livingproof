# SPDX-License-Identifier: Apache-2.0
"""Run from stdin inside the candidate image, without a checkout mount."""

import os
import subprocess
import sys
from importlib import metadata


def check_plugin(command, package, expected):
    group = "livingproof.commands"
    # The global entry-point index hides duplicate normalized distribution names.
    owners = [
        (dist.metadata["Name"], dist.version)
        for dist in metadata.distributions()
        for _ in dist.entry_points.select(group=group, name=command)
    ]
    if owners != [(package, expected)]:
        raise SystemExit(f"{command}: expected {package} {expected}, found {owners}")
    subprocess.run(["livingproof", command, "--help"], check=True)
    print(f"Verified {command}: {package} {expected}", flush=True)


if __name__ == "__main__":
    check_plugin("report", "livingproof-reporter", os.environ["EXPECTED_REPORTER_VERSION"])
    check_plugin("verifier", "livingproof-verifier", os.environ["EXPECTED_VERIFIER_VERSION"])
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
