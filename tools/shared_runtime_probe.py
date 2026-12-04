# SPDX-License-Identifier: Apache-2.0
"""Run from stdin inside the candidate image, without a checkout mount."""

from importlib import metadata
import os
import subprocess
import sys


def check_plugin(command, package, expected):
    group = "livingproof.capability.commands"
    # The global entry-point index hides duplicate normalized distribution names.
    owners = [
        (dist.metadata["Name"], dist.version)
        for dist in metadata.distributions()
        for _ in dist.entry_points.select(group=group, name=command)
    ]
    if owners != [(package, expected)]:
        raise SystemExit(f"{command}: expected {package} {expected}, found {owners}")
    subprocess.run(["livingproof", "capability", command, "--help"], check=True)
    print(f"Verified {command}: {package} {expected}", flush=True)


if __name__ == "__main__":
    verifier = os.environ.get("EXPECTED_VERIFIER_DISTRIBUTION")
    if verifier not in ("capability-verifier", "livingproof-verifier"):
        raise SystemExit(
            "Set EXPECTED_VERIFIER_DISTRIBUTION to capability-verifier or livingproof-verifier "
            "from the reviewed candidate lock."
        )
    check_plugin("report", "livingproof-capability-report", os.environ["EXPECTED_REPORTER_VERSION"])
    check_plugin("verify", verifier, os.environ["EXPECTED_VERIFIER_VERSION"])
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
