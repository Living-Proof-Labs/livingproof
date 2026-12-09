# SPDX-License-Identifier: Apache-2.0
"""Unit tests for tools/system_test.py."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/actions/system-test"))
import system_test  # noqa: E402


def test_load_image_verifies_archive_checksum_and_rejects_tamper(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    archive = dist / "image-amd64.tar"
    archive.write_bytes(b"tar-bytes")
    digest = hashlib.sha256(b"tar-bytes").hexdigest()
    (dist / "SHA256SUMS-amd64").write_text(f"{digest}  image-amd64.tar\n")
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="")

    loaded = system_test.load_image(
        image_artifact="packages-0.0.0-amd64",
        dist_dir=dist,
        runner=fake_run,
    )
    assert loaded == system_test.LOCAL_ARTIFACT_IMAGE
    assert calls == [["docker", "load", "-i", str(archive)]]
    assert f"image={system_test.LOCAL_ARTIFACT_IMAGE}" in out.read_text()

    archive.write_bytes(b"tampered")
    with pytest.raises(system_test.SystemTestError, match="Checksum mismatch"):
        system_test.load_image(
            image_artifact="packages-0.0.0-amd64",
            dist_dir=dist,
            runner=fake_run,
        )


def test_load_image_pulls_pinned_ref_when_no_artifact(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="")

    ref = "ghcr.io/living-proof-labs/livingproof:4.7.1@sha256:" + "a" * 64
    loaded = system_test.load_image(image_ref=ref, runner=fake_run)
    assert loaded == ref
    assert calls == [["docker", "pull", ref]]


@pytest.mark.parametrize("candidate", ["livingproof_verifier-11.4.0", "livingproof_common-1.1.2"])
def test_prepare_image_installs_candidate_offline_and_commits(tmp_path, monkeypatch, candidate):
    cand = tmp_path / "candidate-dist"
    cand.mkdir()
    wheel = cand / f"{candidate}-py3-none-any.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    (cand / "SHA256SUMS").write_text(f"{digest}  {wheel.name}\n")
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="11.4.0\n")

    result = system_test.prepare_image(
        base_image="base:tag",
        candidate_artifact="verifier-candidate",
        candidate_dir=cand,
        mock="pass",
        run_id="42",
        run_attempt="2",
        runner=fake_run,
    )
    assert result["image"] == "livingproof-system-test:pass-42-2"
    assert result["verifier-version"] == "11.4.0"
    assert result["wheel-name"] == wheel.name
    assert result["wheel-sha256"] == digest
    create_cmd = next(c for c in calls if c[:2] == ["docker", "create"])
    assert "--network" in create_cmd
    assert create_cmd[create_cmd.index("--network") + 1] == "none"
    assert "livingproof install --artifact" in create_cmd[-1]
    assert "pip check" in create_cmd[-1]
    assert "/tmp/installed_identity.py /mnt/candidate/*.whl" in create_cmd[-1]


def test_prepare_image_without_candidate_queries_base_image(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout="11.3.1\n")

    result = system_test.prepare_image(base_image="base:tag", runner=fake_run)
    assert result == {
        "image": "base:tag",
        "verifier-version": "11.3.1",
        "wheel-name": "",
        "wheel-sha256": "",
    }


def test_check_image_resolves_descriptor(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="/opt/descriptors/mock-evaluator-pass.json\n")

    path = system_test.check_image(image="base:tag", mock="pass", runner=fake_run)
    assert path == "/opt/descriptors/mock-evaluator-pass.json"
    assert len(calls) == 2
    assert "path=/opt/descriptors/mock-evaluator-pass.json" in out.read_text()


def test_record_run_writes_summary_and_pass_outputs(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    def fake_run(cmd, **kwargs):
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="sha256:abc\n")
        return SimpleNamespace(returncode=0, stdout="livingproof 4.7.1\nlivingproof-sim 1.2.1\n")

    outputs = system_test.record_run(
        mock="pass",
        label="Verifier candidate",
        prefix="verifier-candidate",
        candidate_artifact="verifier-candidate-dist",
        run_id="run-99",
        verdict="PASS",
        expected_verifier="11.4.0",
        wheel_name="livingproof_verifier-11.4.0-py3-none-any.whl",
        wheel_sha256="deadbeef",
        results_artifact="verifier-candidate-results-pass-10-1",
        run_json="",
        job_status="success",
        image="livingproof-system-test:pass-10-1",
        github_run_id="10",
        github_run_attempt="1",
        runner=fake_run,
    )
    assert outputs["report-name"] == "verifier-candidate-report-pass-10-1"
    assert "verdict=PASS" in out.read_text()
    summary_text = summary.read_text()
    assert "### Verifier candidate (pass: success)" in summary_text
    assert "Candidate wheel: `livingproof_verifier-11.4.0-py3-none-any.whl`" in summary_text
    assert "livingproof-sim 1.2.1" in summary_text


def test_record_run_handles_missing_docker_cli(tmp_path, monkeypatch):
    import json

    out = tmp_path / "gh_output"
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    obs = tmp_path / "trials/t/observation/sim-observations.mcap"
    obs.parent.mkdir(parents=True)
    obs.write_bytes(b"mcap")
    run_json = tmp_path / "run.json"
    run_json.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "provenance": {
                    "simulator": {
                        "name": "mock",
                        "distribution": "livingproof-sim",
                        "version": "1.2.1",
                        "entry_point": "livingproof_sim.contract:FakeSimulator",
                    }
                },
                "artifacts": [
                    {"role": "observation", "path": "trials/t/observation/sim-observations.mcap"}
                ],
            }
        )
    )

    def missing_docker(cmd, **kwargs):
        raise FileNotFoundError("docker")

    outputs = system_test.record_run(
        mock="pass",
        label="Integration run",
        prefix="integration",
        candidate_artifact="",
        run_id="run-1",
        verdict="PASS",
        expected_verifier="11.2.0",
        wheel_name="",
        wheel_sha256="",
        results_artifact="results",
        run_json=str(run_json),
        job_status="success",
        image="unused",
        github_run_id="100",
        github_run_attempt="1",
        runner=missing_docker,
    )
    assert outputs["report-name"] == "livingproof-report-100-1"
    summary_text = summary.read_text()
    assert "Image: `unused` (unknown)" in summary_text
    assert "Simulator: `mock`, livingproof-sim 1.2.1" in summary_text


def _write_advisory_run(tmp_path, *, evaluator_results):
    import json

    run_dir = tmp_path / "run"
    obs = run_dir / "trials/t/observation/sim-observations.mcap"
    obs.parent.mkdir(parents=True, exist_ok=True)
    obs.write_bytes(b"mcap")
    artifacts = [{"role": "observation", "path": "trials/t/observation/sim-observations.mcap"}]
    for idx, payload in enumerate(evaluator_results):
        rel = f"evaluators/mock-{idx}/t.json"
        target = run_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload))
        artifacts.append({"role": "evaluator-result", "path": rel})
    run_json = run_dir / "run.json"
    run_json.write_text(
        json.dumps(
            {
                "verdict": "INCONCLUSIVE",
                "provenance": {
                    "simulator": {
                        "name": "mock",
                        "distribution": "livingproof-sim",
                        "version": "1.2.1",
                        "entry_point": "livingproof_sim.contract:FakeSimulator",
                    }
                },
                "artifacts": artifacts,
            }
        )
    )
    return run_json


def test_verify_verdict_advisory_requires_exactly_one_evaluator_result(tmp_path):
    ok_run = _write_advisory_run(
        tmp_path / "ok",
        evaluator_results=[{"advisory": {"note": "check"}}],
    )
    system_test.verify_verdict(
        verdict="INCONCLUSIVE",
        expected="INCONCLUSIVE",
        run_id="run-1",
        run_json=ok_run,
        mock="advisory",
    )

    zero_run = _write_advisory_run(tmp_path / "zero", evaluator_results=[])
    with pytest.raises(system_test.SystemTestError, match="expected one evaluator result, found 0"):
        system_test.verify_verdict(
            verdict="INCONCLUSIVE",
            expected="INCONCLUSIVE",
            run_id="run-2",
            run_json=zero_run,
            mock="advisory",
        )

    two_run = _write_advisory_run(
        tmp_path / "two",
        evaluator_results=[{"advisory": {"a": 1}}, {"advisory": {"b": 2}}],
    )
    with pytest.raises(system_test.SystemTestError, match="expected one evaluator result, found 2"):
        system_test.verify_verdict(
            verdict="INCONCLUSIVE",
            expected="INCONCLUSIVE",
            run_id="run-3",
            run_json=two_run,
            mock="advisory",
        )

    missing_key_run = _write_advisory_run(tmp_path / "missing", evaluator_results=[{}])
    with pytest.raises(system_test.SystemTestError, match="no advisory key"):
        system_test.verify_verdict(
            verdict="INCONCLUSIVE",
            expected="INCONCLUSIVE",
            run_id="run-4",
            run_json=missing_key_run,
            mock="advisory",
        )
