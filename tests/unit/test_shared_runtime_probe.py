# SPDX-License-Identifier: Apache-2.0
"""Rehearse exact command ownership using local, synthetic distribution metadata."""

from importlib import metadata
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

PROBE = Path(__file__).resolve().parents[2] / "tools" / "shared_runtime_probe.py"
OLD = "capability-verifier"
NEW = "livingproof-verifier"
REPORTER = "livingproof-capability-report"


def distribution(root, name, version, command):
    dist_info = root / f"{name.replace('-', '_')}-{version}.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="utf-8")
    (dist_info / "entry_points.txt").write_text(
        f"[livingproof.capability.commands]\n{command} = fixture:no_code_loaded\n", encoding="utf-8"
    )


@pytest.fixture
def calls(tmp_path, monkeypatch):
    discover = metadata.distributions
    site_roots = [str(tmp_path), str(tmp_path / "other-site")]
    monkeypatch.setattr(metadata, "distributions", lambda: discover(path=site_roots))
    monkeypatch.setenv("EXPECTED_REPORTER_VERSION", "5.4.3")
    monkeypatch.setenv("EXPECTED_VERIFIER_VERSION", "2.3.4")
    commands = []

    def run(command, *, check):
        assert check
        commands.append(command)

    monkeypatch.setattr(subprocess, "run", run)
    return commands


@pytest.mark.parametrize("owner", [OLD, NEW])
def test_accepts_only_the_selected_distribution_and_checks_both_commands(
    owner, tmp_path, monkeypatch, calls
):
    distribution(tmp_path, REPORTER, "5.4.3", "report")
    distribution(tmp_path, owner, "2.3.4", "verify")
    monkeypatch.setenv("EXPECTED_VERIFIER_DISTRIBUTION", owner)

    runpy.run_path(str(PROBE), run_name="__main__")

    assert calls == [
        ["livingproof", "capability", "report", "--help"],
        ["livingproof", "capability", "verify", "--help"],
        [sys.executable, "-m", "pip", "check"],
    ]


@pytest.mark.parametrize(
    ("expected", "installed"),
    [
        (OLD, [(NEW, "2.3.4")]),
        (NEW, [(OLD, "2.3.4")]),
        (NEW, [(NEW, "2.3.3")]),
        (NEW, [(OLD, "2.3.4"), (NEW, "2.3.4")]),
        (NEW, []),
    ],
)
def test_refuses_opposite_name_wrong_version_duplicate_owners_and_absent_entry(
    expected, installed, tmp_path, monkeypatch, calls
):
    distribution(tmp_path, REPORTER, "5.4.3", "report")
    for name, version in installed:
        distribution(tmp_path, name, version, "verify")
    monkeypatch.setenv("EXPECTED_VERIFIER_DISTRIBUTION", expected)

    with pytest.raises(SystemExit, match=f"verify: expected {expected} 2.3.4"):
        runpy.run_path(str(PROBE), run_name="__main__")

    assert calls == [["livingproof", "capability", "report", "--help"]]


@pytest.mark.parametrize("duplicate_version", ["2.3.3", "2.3.4"])
def test_refuses_second_same_name_provider_even_when_the_first_matches(
    duplicate_version, tmp_path, monkeypatch, calls
):
    distribution(tmp_path, REPORTER, "5.4.3", "report")
    distribution(tmp_path, NEW, "2.3.4", "verify")
    other_site = tmp_path / "other-site"
    other_site.mkdir()
    distribution(other_site, NEW, duplicate_version, "verify")
    monkeypatch.setenv("EXPECTED_VERIFIER_DISTRIBUTION", NEW)

    # The expected provider is earlier on the simulated search path.
    assert [dist.version for dist in metadata.distributions() if dist.metadata["Name"] == NEW] == [
        "2.3.4",
        duplicate_version,
    ]
    with pytest.raises(SystemExit, match=f"verify: expected {NEW} 2.3.4") as refusal:
        runpy.run_path(str(PROBE), run_name="__main__")

    assert repr([(NEW, "2.3.4"), (NEW, duplicate_version)]) in str(refusal.value)
    assert calls == [["livingproof", "capability", "report", "--help"]]


@pytest.mark.parametrize("owner", [None, "", "capability_verifier", "other-distribution"])
def test_requires_an_exact_supported_expectation_in_the_probe(owner, monkeypatch, calls):
    if owner is None:
        monkeypatch.delenv("EXPECTED_VERIFIER_DISTRIBUTION", raising=False)
    else:
        monkeypatch.setenv("EXPECTED_VERIFIER_DISTRIBUTION", owner)

    with pytest.raises(SystemExit, match="Set EXPECTED_VERIFIER_DISTRIBUTION"):
        runpy.run_path(str(PROBE), run_name="__main__")

    assert calls == []


def test_reporter_still_requires_its_exact_version(tmp_path, monkeypatch, calls):
    distribution(tmp_path, REPORTER, "5.4.2", "report")
    distribution(tmp_path, NEW, "2.3.4", "verify")
    monkeypatch.setenv("EXPECTED_VERIFIER_DISTRIBUTION", NEW)

    with pytest.raises(SystemExit, match="report: expected livingproof-capability-report 5.4.3"):
        runpy.run_path(str(PROBE), run_name="__main__")

    assert calls == []
