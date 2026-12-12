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


def test_plan_runs_the_three_mock_cases_unless_the_caller_expects_a_verdict():
    assert system_test.plan_cases() == {"include": [
        {"mock": "pass", "verdict": "PASS"},
        {"mock": "fail", "verdict": "FAIL"},
        {"mock": "advisory", "verdict": "INCONCLUSIVE"},
    ]}
    assert system_test.plan_cases(sim="mujoco", expected="PASS") == {
        "include": [{"mock": "pass", "verdict": "PASS"}]}
    assert system_test.plan_cases(expected="FAIL") == {
        "include": [{"mock": "pass", "verdict": "FAIL"}]}
    for expected in ("", "pass", "MAYBE"):
        with pytest.raises(system_test.SystemTestError, match="mujoco"):
            system_test.plan_cases(sim="mujoco", expected=expected)


def test_plan_writes_the_matrix_output(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert system_test.main(["plan", "--sim", "mujoco", "--expected", "PASS"]) == 0
    assert out.read_text() == 'matrix={"include":[{"mock":"pass","verdict":"PASS"}]}\n'
    assert system_test.main(["plan", "--sim", "mujoco"]) == 1


def test_prepare_image_rejects_a_verifier_version_the_caller_did_not_ask_for(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_output"))

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout="11.3.1\n")

    asked = system_test.prepare_image(
        base_image="base:tag", expected_verifier="11.3.1", runner=fake_run)
    assert asked["verifier-version"] == "11.3.1"
    with pytest.raises(system_test.SystemTestError, match="'11.3.1'.*'11.4.0'"):
        system_test.prepare_image(
            base_image="base:tag", expected_verifier="11.4.0", runner=fake_run)


def _entry_point_dist(folder, *sims):
    info = folder / "fixture_sims-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fixture-sims\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        "[livingproof.sims]\n" + "".join(f"{name} = fixture:{name}\n" for name in sims))


def test_check_image_requires_the_requested_simulator_entry_point(tmp_path, monkeypatch):
    import os
    import subprocess

    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_output"))
    _entry_point_dist(tmp_path / "site", "mock", "mujoco")
    _entry_point_dist(tmp_path / "mock-only", "mock")

    def in_site(site):
        def runner(cmd, **kwargs):
            if "livingproof_evaluator_mock" in " ".join(cmd):
                return SimpleNamespace(returncode=0, stdout="/descriptors/mock.json\n")
            at = cmd.index("-c")
            return subprocess.run(
                [sys.executable, "-c", *cmd[at + 1:]], check=True, capture_output=True,
                env={**os.environ, "PYTHONPATH": str(site)})
        return runner

    site = tmp_path / "site"
    assert system_test.check_image(
        image="img", mock="pass", sim="mujoco", runner=in_site(site)) == "/descriptors/mock.json"
    mock_only = tmp_path / "mock-only"
    system_test.check_image(image="img", mock="pass", runner=in_site(mock_only))
    with pytest.raises(subprocess.CalledProcessError):
        system_test.check_image(image="img", mock="pass", sim="mujoco", runner=in_site(mock_only))


def test_verify_verdict_and_record_use_the_requested_simulator(tmp_path, monkeypatch):
    import json

    run_dir = tmp_path / "run"
    mcap = run_dir / "trials/t/observation/sim-observations.mcap"
    mcap.parent.mkdir(parents=True)
    mcap.write_bytes(b"mcap")
    simulator = {"name": "mujoco", "distribution": "livingproof-sim-mujoco",
                 "version": "0.4.0", "entry_point": "mujoco_sim:Sim"}
    run_json = run_dir / "run.json"
    run_json.write_text(json.dumps({
        "verdict": "PASS",
        "provenance": {"simulator": simulator},
        "artifacts": [{"role": "observation", "path": "trials/t/observation/sim-observations.mcap"}],
    }))
    verdict = dict(verdict="PASS", expected="PASS", run_id="run-1", run_json=run_json, mock="pass")
    system_test.verify_verdict(sim="mujoco", **verdict)
    with pytest.raises(system_test.SystemTestError, match="'mujoco', expected 'mock'"):
        system_test.verify_verdict(**verdict)

    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    system_test.record_run(
        mock="pass", label="Real sim", prefix="integration", candidate_artifact="",
        run_id="run-1", verdict="PASS", expected_verifier="11.3.1", wheel_name="",
        wheel_sha256="", results_artifact="results", run_json=str(run_json),
        job_status="success", image="", github_run_id="1", github_run_attempt="1",
        sim="mujoco")
    assert "Simulator: `mujoco`, livingproof-sim-mujoco 0.4.0" in summary.read_text()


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


def _registry(index, *, digest_header=None, tag_digest=None, missing=()):
    """Fake urlopen serving a ghcr token, a manifest by digest and the same manifest by tag."""
    import io
    import json
    import urllib.error

    digest = system_test.IMAGE_REF_PATTERN.fullmatch(system_test.DEFAULT_IMAGE_REF)["digest"]
    seen = []

    class Response(io.BytesIO):
        def __init__(self, body, headers):
            super().__init__(body)
            self.headers = headers

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout):
        url = request.full_url
        seen.append(url)
        if any(url.endswith(item) for item in missing):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if "/token?" in url:
            return Response(json.dumps({"token": "anonymous"}).encode(), {})
        assert request.get_header("Authorization") == "Bearer anonymous"
        assert "manifest.list.v2+json" in request.get_header("Accept")
        header = tag_digest if url.endswith("/4.8.3") and tag_digest else digest_header or digest
        return Response(json.dumps(index).encode(), {"Docker-Content-Digest": header})

    return opener, seen, digest


MULTI_ARCH = {"manifests": [
    {"platform": {"os": "linux", "architecture": "amd64"}},
    {"platform": {"os": "linux", "architecture": "arm64"}},
]}


def test_default_image_ref_is_a_full_release_tag_and_digest():
    match = system_test.IMAGE_REF_PATTERN.fullmatch(system_test.DEFAULT_IMAGE_REF)
    assert match, system_test.DEFAULT_IMAGE_REF
    assert match["repository"] == "living-proof-labs/livingproof"
    assert system_test.DEFAULT_IMAGE_PLATFORMS == ("linux/amd64", "linux/arm64")


def test_resolve_image_ref_accepts_a_published_multi_arch_index():
    opener, seen, digest = _registry(MULTI_ARCH)
    assert system_test.resolve_image_ref(opener=opener) == digest
    assert seen == [
        "https://ghcr.io/token?scope=repository:living-proof-labs/livingproof:pull",
        f"https://ghcr.io/v2/living-proof-labs/livingproof/manifests/{digest}",
        "https://ghcr.io/v2/living-proof-labs/livingproof/manifests/4.8.3",
    ]


def test_resolve_image_ref_rejects_a_digest_ghcr_does_not_have():
    digest = system_test.IMAGE_REF_PATTERN.fullmatch(system_test.DEFAULT_IMAGE_REF)["digest"]
    opener, _, _ = _registry(MULTI_ARCH, missing=(digest,))
    with pytest.raises(system_test.SystemTestError, match="HTTP 404"):
        system_test.resolve_image_ref(opener=opener)


def test_resolve_image_ref_rejects_a_digest_that_is_not_the_tag():
    opener, _, _ = _registry(MULTI_ARCH, tag_digest="sha256:" + "b" * 64)
    with pytest.raises(system_test.SystemTestError, match="tag 4.8.3 resolves to sha256:b"):
        system_test.resolve_image_ref(opener=opener)


def test_resolve_image_ref_rejects_a_single_arch_image():
    opener, _, _ = _registry({"manifests": MULTI_ARCH["manifests"][:1]})
    with pytest.raises(system_test.SystemTestError, match="lacks linux/arm64"):
        system_test.resolve_image_ref(opener=opener)
    opener, _, _ = _registry({"schemaVersion": 2, "layers": []})
    with pytest.raises(system_test.SystemTestError, match="not a multi-platform image index"):
        system_test.resolve_image_ref(opener=opener)


def test_resolve_image_ref_rejects_a_tagless_or_digestless_ref():
    for ref in (
        "ghcr.io/living-proof-labs/livingproof:4.8.3",
        "ghcr.io/living-proof-labs/livingproof@sha256:" + "a" * 64,
        "ghcr.io/living-proof-labs/livingproof:latest@sha256:" + "a" * 64,
    ):
        with pytest.raises(system_test.SystemTestError, match="is not a ghcr.io"):
            system_test.resolve_image_ref(ref, opener=lambda *a, **k: None)
