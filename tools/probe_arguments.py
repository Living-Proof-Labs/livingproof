# SPDX-License-Identifier: Apache-2.0
"""Checkout-side expectations for the root image's isolated consumer probe."""
import tomllib


def root_probe_arguments(root):
    lock = tomllib.loads((root / "uv.lock").read_text())
    reporter, = [p["version"] for p in lock["package"]
                 if p["name"] == "livingproof-capability-report"]
    return ["-e", f"EXPECTED_REPORTER_VERSION={reporter}"]
