# SPDX-License-Identifier: Apache-2.0
"""tools/check_sim_run.py fails an integration cell unless the simulator was used (#294)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/actions/system-test"))
import check_sim_run  # noqa: E402

OBSERVATION = "trials/t/observation/sim-observations.mcap"
SIMULATOR = {
    "name": "mock",
    "distribution": "livingproof-sim",
    "version": "1.2.1",
    "entry_point": "livingproof_sim.contract:FakeSimulator",
}


def _run(tmp_path, *, simulator=SIMULATOR, artifacts=None, write_file=True):
    if artifacts is None:
        artifacts = [{"role": "observation", "path": OBSERVATION}]
    provenance = {"verifier_version": "11.3.1"}
    if simulator is not None:
        provenance["simulator"] = simulator
    if write_file:
        (tmp_path / OBSERVATION).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / OBSERVATION).write_bytes(b"mcap")
    run_json = tmp_path / "run.json"
    run_json.write_text(json.dumps({"provenance": provenance, "artifacts": artifacts}))
    return run_json


def test_accepts_the_mock_simulator_and_its_observation(tmp_path):
    simulator = check_sim_run.check(_run(tmp_path))
    assert simulator["name"] == "mock"
    assert check_sim_run.summary_line(simulator) == (
        "- Simulator: `mock`, livingproof-sim 1.2.1, "
        "entry point `livingproof_sim.contract:FakeSimulator`")


def test_a_run_without_provenance_simulator_fails(tmp_path):
    with pytest.raises(check_sim_run.SimCheckError, match="provenance.simulator"):
        check_sim_run.check(_run(tmp_path, simulator=None))


def test_a_run_with_the_wrong_simulator_name_fails(tmp_path):
    with pytest.raises(check_sim_run.SimCheckError, match="'other'"):
        check_sim_run.check(_run(tmp_path, simulator={**SIMULATOR, "name": "other"}))


def test_a_run_without_the_sim_observation_artifact_fails(tmp_path):
    robot_only = [{"role": "observation", "path": "trials/t/observation/observations.mcap"}]
    with pytest.raises(check_sim_run.SimCheckError, match="sim-observations.mcap"):
        check_sim_run.check(_run(tmp_path, artifacts=robot_only))
    wrong_role = [{"role": "evaluator-result", "path": OBSERVATION}]
    with pytest.raises(check_sim_run.SimCheckError, match="sim-observations.mcap"):
        check_sim_run.check(_run(tmp_path, artifacts=wrong_role))


def test_an_artifact_that_is_not_on_disk_fails(tmp_path):
    with pytest.raises(check_sim_run.SimCheckError, match="not on disk"):
        check_sim_run.check(_run(tmp_path, write_file=False))


def test_an_unreadable_run_json_fails(tmp_path):
    with pytest.raises(check_sim_run.SimCheckError, match="cannot read"):
        check_sim_run.check(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    with pytest.raises(check_sim_run.SimCheckError, match="cannot read"):
        check_sim_run.check(bad)


def test_command_exit_codes_and_summary_line(tmp_path):
    script = ROOT / ".github/actions/system-test/check_sim_run.py"
    good = subprocess.run([sys.executable, str(script), str(_run(tmp_path / "good"))],
                          capture_output=True, text=True)
    assert good.returncode == 0, good.stderr
    assert good.stdout.startswith("- Simulator: `mock`")
    bad = subprocess.run(
        [sys.executable, str(script), str(_run(tmp_path / "bad", simulator=None))],
        capture_output=True, text=True)
    assert bad.returncode == 1
    assert bad.stdout == ""
    assert "Simulator check failed" in bad.stderr
