# SPDX-License-Identifier: Apache-2.0
"""Unit tests for tools/system_test.py."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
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
def test_prepare_image_runs_the_package_sync_for_the_candidate(tmp_path, monkeypatch, candidate):
    cand = tmp_path / "candidate-dist"
    cand.mkdir()
    wheel = cand / f"{candidate}-py3-none-any.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    (cand / "SHA256SUMS").write_text(f"{digest}  {wheel.name}\n")
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    monkeypatch.setattr(system_test.shutil, "which", lambda name: "/usr/bin/uv")

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout='{"verifier": "11.4.0", "lock_sha256": "abc123"}\n')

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
    assert result["lock-sha256"] == "abc123"
    # The action only forwards its inputs: the package's CLI does the sync, run by the host's uv.
    assert not [c for c in calls if c[0] == "docker"]
    (cmd,) = calls
    assert cmd[:2] == ["/usr/bin/uv", "run"]
    script = cmd.index(str(system_test.SYNC_SCRIPT))
    assert cmd[script - 2:script] == ["python", "-I"]
    assert cmd[script + 1] == "build-candidate-image"
    options = dict(zip(cmd[script + 2::2], cmd[script + 3::2]))
    assert options["--base-image"] == "base:tag"
    assert options["--wheel-name"] == wheel.name
    assert options["--target-image"] == "livingproof-system-test:pass-42-2"
    assert options["--uv-bin"] == "/usr/bin/uv"


def test_prepare_image_reports_a_failed_candidate_sync(tmp_path, monkeypatch):
    cand = tmp_path / "candidate-dist"
    cand.mkdir()
    wheel = cand / "livingproof_verifier-11.4.0-py3-none-any.whl"
    wheel.write_bytes(b"wheel-bytes")
    (cand / "SHA256SUMS").write_text(f"{hashlib.sha256(b'wheel-bytes').hexdigest()}  {wheel.name}\n")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_output"))
    monkeypatch.setattr(system_test.shutil, "which", lambda name: "/usr/bin/uv")

    def fake_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd)

    with pytest.raises(system_test.SystemTestError):
        system_test.prepare_image(base_image="base:tag", candidate_artifact="c",
                                  candidate_dir=cand, runner=fake_run)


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


def test_prepare_image_wheel_dir_forwards_to_overlay_script_without_uv(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(system_test.shutil, "which", lambda name: None)

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "require-verifier" in cmd:
            return SimpleNamespace(returncode=0, stdout="20.6.0\n")
        payload = {
            "image": "livingproof-system-test:overlay-7-1-abcdef123456",
            "base_image": "base:tag",
            "wheels": ["lpl_t1-1.0.0-py3-none-any.whl"],
            "wheel_sha256": {"lpl_t1-1.0.0-py3-none-any.whl": "ab" * 32},
            "manifest_sha256": "cd" * 32,
            "verifier": "20.6.0",
        }
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload) + "\n")

    result = system_test.prepare_image(
        base_image="base:tag",
        wheel_dir=str(tmp_path / "t1-wheel"),
        post_install="python -m lpl_t1.runtime /opt/t1",
        writable_dirs="/opt/t1/.cache",
        overlay_env="LIVINGPROOF_BOOSTER_T1_ROOT=/opt/t1",
        expected_verifier="20.6.0",
        run_id="7",
        run_attempt="1",
        runner=fake_run,
    )
    assert result == {
        "image": "livingproof-system-test:overlay-7-1-abcdef123456",
        "verifier-version": "20.6.0",
        "wheel-name": "lpl_t1-1.0.0-py3-none-any.whl",
        "wheel-sha256": "ab" * 32,
    }
    overlay_cmd, verify_cmd = calls
    assert overlay_cmd[:3] == [sys.executable, "-I", str(system_test.OVERLAY_SCRIPT)]
    assert "--base-image=base:tag" in overlay_cmd
    assert f"--wheel-dir={tmp_path / 't1-wheel'}" in overlay_cmd
    assert "--post-install=python -m lpl_t1.runtime /opt/t1" in overlay_cmd
    assert "--writable-dirs=/opt/t1/.cache" in overlay_cmd
    assert "--env=LIVINGPROOF_BOOSTER_T1_ROOT=/opt/t1" in overlay_cmd
    assert "require-verifier" in verify_cmd
    assert f"image={result['image']}" in out.read_text()


def test_prepare_image_rejects_candidate_artifact_combined_with_wheel_dir(tmp_path):
    with pytest.raises(system_test.SystemTestError, match="Cannot pass both"):
        system_test.prepare_image(
            base_image="base:tag",
            candidate_artifact="cand",
            wheel_dir=str(tmp_path),
        )


def test_prepare_image_wheel_dir_propagates_error_detail_and_multi_wheel(tmp_path, monkeypatch):
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    def multi_run(cmd, **kwargs):
        payload = {
            "image": "livingproof-system-test:overlay-8-1-abcdef123456",
            "wheels": ["a-1.0-py3-none-any.whl", "b-2.0-py3-none-any.whl"],
            "wheel_name": "a-1.0-py3-none-any.whl,b-2.0-py3-none-any.whl",
            "wheel_sha256": {"a-1.0-py3-none-any.whl": "11" * 32, "b-2.0-py3-none-any.whl": "22" * 32},
            "wheel_digest": "33" * 32,
            "manifest_sha256": "33" * 32,
            "verifier": "20.6.0",
        }
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload) + "\n")

    result = system_test.prepare_image(
        base_image="base:tag",
        wheel_dir=str(tmp_path),
        runner=multi_run,
    )
    assert result["wheel-name"] == "a-1.0-py3-none-any.whl,b-2.0-py3-none-any.whl"
    assert result["wheel-sha256"] == "33" * 32

    def failing_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(
            1, cmd, output="", stderr="ERROR: Checksum mismatch for pkg.whl"
        )

    with pytest.raises(system_test.SystemTestError, match="Checksum mismatch for pkg.whl"):
        system_test.prepare_image(
            base_image="base:tag",
            wheel_dir=str(tmp_path),
            runner=failing_run,
        )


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


FAKE_DOCKER = """#!/usr/bin/env python3
import os, subprocess, sys
args = sys.argv[1:]
assert args[0] == "run", args
at = args.index("--entrypoint")
entrypoint, rest = args[at + 1], args[at + 3:]
if entrypoint.endswith("/livingproof"):
    rest = ["-c", "from livingproof.cli import main; main()", *rest]
sys.exit(subprocess.run([os.environ["FAKE_DOCKER_PYTHON"], *rest]).returncode)
"""


@pytest.fixture
def image(tmp_path, monkeypatch):
    """A fake docker that runs the image's commands here, in a site with the given distributions."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    site = tmp_path / "site"
    site.mkdir()
    (site / "livingproof_evaluator_mock.py").write_text("from pathlib import Path\nDESCRIPTORS_ROOT = Path('/descriptors')\n")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv("FAKE_DOCKER_PYTHON", sys.executable)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_output"))

    def install(name, version, *sims):
        info = site / f"{name.replace('-', '_')}-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        if sims:
            (info / "entry_points.txt").write_text(
                "[livingproof.sims]\n" + "".join(f"{sim} = fixture:{sim}\n" for sim in sims))

    return install


def test_prepare_image_has_the_image_check_the_verifier_version_it_was_asked_for(image):
    image("livingproof-verifier", "11.3.1")
    asked = system_test.prepare_image(base_image="base:tag", expected_verifier="11.3.1")
    assert asked["verifier-version"] == "11.3.1"
    assert system_test.prepare_image(base_image="base:tag")["verifier-version"] == "11.3.1"
    with pytest.raises(system_test.SystemTestError, match="'11.4.0'"):
        system_test.prepare_image(base_image="base:tag", expected_verifier="11.4.0")


def test_candidate_image_is_checked_for_the_requested_verifier_version(tmp_path, monkeypatch):
    import subprocess

    cand = tmp_path / "candidate-dist"
    cand.mkdir()
    wheel = cand / "livingproof_verifier-11.4.0-py3-none-any.whl"
    wheel.write_bytes(b"wheel-bytes")
    (cand / "SHA256SUMS").write_text(f"{hashlib.sha256(b'wheel-bytes').hexdigest()}  {wheel.name}\n")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh_output"))
    installed = {"version": "11.4.0"}

    def fake_run(cmd, **kwargs):
        if "require-verifier" in cmd:
            assert cmd[cmd.index("--entrypoint") + 2] == "livingproof-system-test:pass-1-1"
            if cmd[-1] != installed["version"]:
                raise subprocess.CalledProcessError(1, cmd)
        return SimpleNamespace(returncode=0, stdout='{"verifier": "11.4.0", "lock_sha256": "abc123"}\n')

    ask = dict(base_image="base:tag", candidate_artifact="c", candidate_dir=cand, run_id="1",
               run_attempt="1", runner=fake_run)
    assert system_test.prepare_image(expected_verifier="11.4.0", **ask)["verifier-version"] == "11.4.0"
    with pytest.raises(system_test.SystemTestError, match="'11.5.0'"):
        system_test.prepare_image(expected_verifier="11.5.0", **ask)


def test_the_action_script_forwards_the_requested_verifier_and_simulator(image, capsys):
    image("livingproof-verifier", "11.3.1")
    image("fixture-sims", "1.0", "mock")
    prepare = ["prepare-image", "--base-image", "base:tag", "--expected-verifier"]
    assert system_test.main([*prepare, "11.3.1"]) == 0
    assert system_test.main([*prepare, "11.4.0"]) == 1
    assert "'11.4.0'" in capsys.readouterr().err
    check = ["check-image", "--image", "img", "--mock", "pass", "--sim"]
    assert system_test.main([*check, "mock"]) == 0
    assert system_test.main([*check, "gazebo"]) == 1
    assert "no gazebo simulator" in capsys.readouterr().err


def test_check_image_requires_the_requested_simulator_in_the_image(image):
    image("fixture-sims", "1.0", "mock", "mujoco")
    assert system_test.check_image(image="img", mock="pass", sim="mujoco") == "/descriptors/mock-evaluator-pass.json"
    system_test.check_image(image="img", mock="pass")
    with pytest.raises(system_test.SystemTestError, match="no gazebo simulator"):
        system_test.check_image(image="img", mock="pass", sim="gazebo")


def test_verify_verdict_and_record_use_the_requested_simulator(tmp_path, monkeypatch):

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


DEFAULT = system_test.IMAGE_REF_PATTERN.fullmatch(system_test.DEFAULT_IMAGE_REF)


def _registry(index, *, digest_header=None, tag_digest=None, missing=()):
    """Fake urlopen serving a ghcr token, a manifest by digest and the same manifest by tag."""
    import io
    import urllib.error

    digest = DEFAULT["digest"]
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
        header = tag_digest if url.endswith("/" + DEFAULT["tag"]) and tag_digest else digest_header or digest
        return Response(json.dumps(index).encode(), {"Docker-Content-Digest": header})

    return opener, seen, digest


MULTI_ARCH = {"manifests": [
    {"platform": {"os": "linux", "architecture": "amd64"}},
    {"platform": {"os": "linux", "architecture": "arm64"}},
]}


def test_renovate_updates_the_default_image_tag_and_digest_together():
    import re

    config = json.loads((ROOT / "renovate.json").read_text())
    manager, = [
        m for m in config["customManagers"]
        if m.get("depNameTemplate") == "ghcr.io/living-proof-labs/livingproof"
    ]
    assert "custom.regex" in config["enabledManagers"]
    assert (manager["customType"], manager["datasourceTemplate"]) == ("regex", "docker")
    script = ROOT / ".github/actions/system-test/system_test.py"
    # The manager must select the script that holds the default.
    patterns = [pattern.strip("/") for pattern in manager["managerFilePatterns"]]
    assert any(re.search(pattern, script.relative_to(ROOT).as_posix()) for pattern in patterns)
    # And its expression must read the tag and the digest that DEFAULT_IMAGE_REF holds, so a
    # release updates both in one change.
    found = re.search(
        re.sub(r"\(\?<(\w+)>", r"(?P<\1>", manager["matchStrings"][0]), script.read_text())
    assert found, "the Renovate expression no longer matches the default image in the script"
    assert (found["currentValue"], found["currentDigest"]) == (DEFAULT["tag"], DEFAULT["digest"])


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
        f"https://ghcr.io/v2/living-proof-labs/livingproof/manifests/{DEFAULT['tag']}",
    ]


def test_resolve_image_ref_rejects_a_digest_ghcr_does_not_have():
    digest = system_test.IMAGE_REF_PATTERN.fullmatch(system_test.DEFAULT_IMAGE_REF)["digest"]
    opener, _, _ = _registry(MULTI_ARCH, missing=(digest,))
    with pytest.raises(system_test.SystemTestError, match="HTTP 404"):
        system_test.resolve_image_ref(opener=opener)


def test_resolve_image_ref_rejects_a_digest_that_is_not_the_tag():
    opener, _, _ = _registry(MULTI_ARCH, tag_digest="sha256:" + "b" * 64)
    with pytest.raises(system_test.SystemTestError, match=f"tag {DEFAULT['tag']} resolves to sha256:b"):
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
