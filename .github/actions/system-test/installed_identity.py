# SPDX-License-Identifier: Apache-2.0
"""Read candidate and Verifier identities inside the offline target environment."""
import json
import sys
from importlib.metadata import distribution, version
from pathlib import Path

from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version


def verifier_version(wheel, receipt):
    # The installer validates staged wheel METADATA against its filename and digest.
    name, expected, _, _ = parse_wheel_filename(wheel.name)
    row, = receipt["installed"]
    installed = distribution(name)
    if (row["name"] != name or Version(row["version"]) != expected
            or canonicalize_name(installed.metadata["Name"]) != name
            or installed.version != row["version"]):
        raise ValueError(f"Installed candidate identity differs from {wheel.name}")
    return str(Version(version("livingproof-verifier")))


if __name__ == "__main__":
    print(verifier_version(Path(sys.argv[1]), json.load(sys.stdin)))
