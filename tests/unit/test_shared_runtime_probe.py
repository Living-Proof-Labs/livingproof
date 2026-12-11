# SPDX-License-Identifier: Apache-2.0
"""The shared-runtime rehearsal must see every installed command provider."""

import runpy
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

PROBE = Path(__file__).resolve().parents[2] / "tools" / "shared_runtime_probe.py"


class VerifierDistribution(metadata.Distribution):
    """Supply in-memory dist-info; use importlib's actual entry-point parser."""

    def __init__(self, version):
        self.fixture_version = version

    def read_text(self, filename):
        if filename == "METADATA":
            return f"Name: livingproof-verifier\nVersion: {self.fixture_version}\n"
        if filename == "entry_points.txt":
            return "[livingproof.commands]\nverifier = fixture:not_imported\n"
        return None

    def locate_file(self, path):
        raise AssertionError(f"No fixture files should be read: {path}")


@pytest.mark.parametrize("duplicate_version", ["13.0.0", "12.0.0"])
def test_probe_refuses_a_second_same_name_provider(monkeypatch, duplicate_version):
    # The expected provider comes first so global entry-point deduplication hides the second.
    providers = [VerifierDistribution("13.0.0"), VerifierDistribution(duplicate_version)]
    monkeypatch.setattr(metadata, "distributions", lambda **kwargs: iter(providers))
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))

    check_plugin = runpy.run_path(str(PROBE))["check_plugin"]
    message = r"verifier: expected livingproof-verifier 13\.0\.0"
    with pytest.raises(SystemExit, match=message) as exc:
        check_plugin("verifier", "livingproof-verifier", "13.0.0")

    owners = [("livingproof-verifier", "13.0.0"), ("livingproof-verifier", duplicate_version)]
    assert repr(owners) in str(exc.value)
    assert not calls
