# SPDX-License-Identifier: Apache-2.0
"""The integration job runs pinned actions through the in-run image and does not gate release.

The published-image workflow starts after that verification succeeds. It is not part of
verify.yml, so it cannot fail or delay the PyPI handoff.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
from packaging.version import Version
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import tools.published_image as published_image  # noqa: E402

WORKFLOW = ROOT / ".github/workflows" / "verify.yml"
SYSTEM_TEST = ROOT / ".github/workflows" / "system-test.yml"
PUBLISHED = ROOT / ".github/workflows" / "published-image.yml"
DISPATCH = ROOT / ".github/workflows" / "dispatch-pypi.yml"
USES = re.compile(
    r"^\s*-?\s*uses:\s*(?P<action>[\w.-]+/[\w./-]+)@(?P<ref>\S+)(?:\s+#\s*(?P<tag>\S+))?\s*$",
    re.MULTILINE,
)
RESULTS_ACTION = "Living-Proof-Labs/livingproof-results-github-actions"
# v2.0.8 retries the artifact zip GET. Later releases still pass.
RESULTS_ACTION_FLOOR = Version("2.0.8")
RELEASE_CLOSURE = (
    "release-boundary",
    "release",
    "assets",
    "manifest",
    "publish",
    "consume-public",
    "consume-public-debian",
    "registry-consumption",
    "documentation",
)


def _job_text(name, path=WORKFLOW):
    if path == WORKFLOW and name == "integration":
        path = SYSTEM_TEST
        name = "system-test"
    text = path.read_text()
    rest = text.split(f"\n  {name}:\n", 1)[1]
    lines = rest.splitlines()
    body = []
    for line in lines:
        if re.match(r"  [A-Za-z0-9-]+:\s*$", line):
            break
        body.append(line)
    return "\n".join(body) + "\n"


def _needs(job):
    needs = job.get("needs") or []
    if isinstance(needs, str):
        return [needs]
    return list(needs)


def test_results_action_pin_is_at_least_the_retry_release():
    pins = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        for match in USES.finditer(path.read_text()):
            if match["action"] == RESULTS_ACTION:
                pins.append((path.name, match))
    assert pins
    for name, match in pins:
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), f"{name}: {match.group(0)}"
        tag = match["tag"] or ""
        assert re.fullmatch(r"v\d+\.\d+\.\d+", tag), f"{name}: {match.group(0)}"
        assert Version(tag[1:]) >= RESULTS_ACTION_FLOOR, f"{name} comment {tag} is below v2.0.8"


def test_integration_gates_registry_and_verifier_candidate_is_not_required():
    text = WORKFLOW.read_text()
    assert "breaking-change" not in text
    jobs = yaml.safe_load(text)["jobs"]
    assert _needs(jobs["integration"]) == ["verify"]
    assert jobs["integration"]["uses"] == "./.github/workflows/system-test.yml"
    assert "integration" in _needs(jobs["registry"])
    assert "integration" in _needs(jobs["verification-gate"])
    assert [name for name in RELEASE_CLOSURE if name not in jobs] == []
    for name in RELEASE_CLOSURE:
        assert "integration" not in _needs(jobs[name])
    verifier_job = jobs["system-test-verifier"]
    assert verifier_job["name"] == "system-test (verifier candidate, not required)"
    assert verifier_job["uses"] == "./.github/workflows/system-test.yml"
    assert "system-test-verifier" not in _needs(jobs["verification-gate"])
    assert "system-test-verifier" not in _needs(jobs["registry"])


def test_stable_manual_publishes_the_integration_report():
    text = WORKFLOW.read_text()
    jobs = yaml.safe_load(text)["jobs"]
    manual = jobs["stable-manual"]
    assert "integration" in _needs(manual)
    assert manual["if"] == (
        "needs.release.outputs.draft-created == 'true' && needs.publish.result == 'success'"
    )
    steps = manual["steps"]
    download = next(
        step for step in steps
        if step.get("with", {}).get("name") == "${{ needs.integration.outputs.report-name }}"
    )
    assert download["with"]["name"] == "${{ needs.integration.outputs.report-name }}"
    copy_at = next(
        index for index, step in enumerate(steps)
        if step.get("name") == "Copy the integration report into the manual"
    )
    package_at = next(index for index, step in enumerate(steps) if step.get("id") == "package")
    assert copy_at < package_at
    assert "artifacts/docs/html/verification-report" in steps[copy_at]["run"]
    assert "-C artifacts/docs/html" in steps[package_at]["run"]
    assert text.count("uses: Living-Proof-Labs/living-proof-labs.github.io/.github/actions/deploy-pages@") == 1
    assert "uses: actions/deploy-pages@" not in text
    assert _needs(jobs["documentation"]) == ["stable-manual"]
    st = yaml.safe_load(SYSTEM_TEST.read_text())
    assert st[True]["workflow_call"]["outputs"]["report-name"]["value"] == (
        "${{ jobs.system-test.outputs.report-name }}"
    )


def _integration():
    return yaml.safe_load(SYSTEM_TEST.read_text())["jobs"]["system-test"]


def _verdict_gate():
    matches = [
        step for step in _integration()["steps"]
        if step.get("name") == "Require the expected verdict"
    ]
    assert len(matches) == 1
    return matches[0]


def test_recorded_verdict_gate_fails_the_job():
    job = _integration()
    step = _verdict_gate()
    assert "continue-on-error" not in job
    assert "if" not in job
    assert "continue-on-error" not in step
    assert "if" not in step
    assert step["uses"] == "$/.github/actions/system-test"
    assert step["with"]["step"] == "verify-verdict"
    assert step["with"]["expected"] == "${{ matrix.verdict }}"
    assert step["with"]["mock"] == "${{ matrix.mock }}"


SIM_OBSERVATION = "trials/t/observation/sim-observations.mcap"
SIMULATOR = {
    "name": "mock",
    "distribution": "livingproof-sim",
    "version": "1.2.1",
    "entry_point": "livingproof_sim.contract:FakeSimulator",
}


def _write_run(folder, verdict, artifacts=(), simulator=SIMULATOR, observation=True):
    """Write a run.json that records the simulator and its observation, unless told not to."""
    folder.mkdir(parents=True, exist_ok=True)
    listed = list(artifacts)
    provenance = {"verifier_version": "11.3.1"}
    if simulator is not None:
        provenance["simulator"] = simulator
    if observation:
        listed.append({"role": "observation", "path": SIM_OBSERVATION})
        mcap = folder / SIM_OBSERVATION
        mcap.parent.mkdir(parents=True, exist_ok=True)
        mcap.write_bytes(b"mcap")
    run_json = folder / "run.json"
    run_json.write_text(json.dumps(
        {"verdict": verdict, "provenance": provenance, "artifacts": listed}))
    return run_json


ACTION_DIR = ROOT / ".github/actions/system-test"


def _run_gate(verdict, expected, run_json, mock="pass", sim=None):
    return subprocess.run(
        ["bash", str(ACTION_DIR / "run.sh")],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={
            **os.environ,
            "ACTION_PATH": str(ACTION_DIR),
            "INPUT_STEP": "verify-verdict",
            "VERDICT": verdict,
            "EXPECTED": expected,
            "RUN_ID": "run-1",
            "RUN_JSON": str(run_json),
            "MOCK": mock,
            **({"SIM": sim} if sim else {}),
        },
    )


def test_verdict_gate_rejects_a_recorded_mismatch(tmp_path):
    run_json = _write_run(tmp_path, "FAIL")
    matched = _run_gate("PASS", "PASS", run_json)
    assert matched.returncode == 0, matched.stderr
    mismatched = _run_gate("FAIL", "PASS", run_json)
    assert mismatched.returncode != 0
    assert "PASS" in mismatched.stderr


def test_verdict_gate_requires_the_requested_simulator(tmp_path):
    mujoco = {**SIMULATOR, "name": "mujoco"}
    ran_mujoco = _write_run(tmp_path / "mujoco", "PASS", simulator=mujoco)
    ran_mock = _write_run(tmp_path / "mock", "PASS")
    assert _run_gate("PASS", "PASS", ran_mujoco, sim="mujoco").returncode == 0
    # A run that quietly fell back to mock must not satisfy a mujoco request.
    fell_back = _run_gate("PASS", "PASS", ran_mock, sim="mujoco")
    assert fell_back.returncode != 0
    assert "'mock'" in fell_back.stderr and "'mujoco'" in fell_back.stderr
    # Without a request the mock default still applies.
    assert _run_gate("PASS", "PASS", ran_mock).returncode == 0
    assert _run_gate("PASS", "PASS", ran_mujoco).returncode != 0


@pytest.mark.parametrize("step", ["verify-run", "verify-report"])
def test_image_checks_expect_the_requested_simulator(tmp_path, step):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$DOCKER_ARGS"\n')
    (bin_dir / "docker").chmod(0o755)

    def expected_simulator(sim):
        args = tmp_path / f"{step}-{sim}.args"
        subprocess.run(
            ["bash", str(ACTION_DIR / "run.sh")],
            check=True,
            env={
                **os.environ,
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "DOCKER_ARGS": str(args),
                "ACTION_PATH": str(ACTION_DIR),
                "INPUT_STEP": step,
                "RUNNER_TEMP": str(tmp_path),
                "MOCK": "pass",
                "RUN_JSON": str(tmp_path / "integration-results-pass/runs/r/run.json"),
                "RUN_ID": "r",
                "EXPECTED": "PASS",
                "EXPECTED_VERIFIER": "11.3.1",
                "IMAGE": "img",
                **({"SIM": sim} if sim else {}),
            },
        )
        lines = args.read_text().splitlines()
        return lines[lines.index("--expected-simulator") + 1]

    assert expected_simulator("mujoco") == "mujoco"
    assert expected_simulator(None) == "mock"


def test_advisory_cell_requires_the_advisory_key(tmp_path):
    def run_case(name, payload):
        folder = tmp_path / name
        relative = "evaluators/mock-evaluator-advisory/result.json"
        result = folder / relative
        result.parent.mkdir(parents=True)
        result.write_text(json.dumps(payload))
        run_json = _write_run(
            folder, "INCONCLUSIVE", [{"role": "evaluator-result", "path": relative}])
        return _run_gate("INCONCLUSIVE", "INCONCLUSIVE", run_json, mock="advisory")

    recorded = run_case("recorded", {"advisory": {"summary": "fixture", "details": "fixture"}})
    assert recorded.returncode == 0, recorded.stderr
    for name, payload in (
        ("empty", {}),
        ("unrecognised", {"scenario": {"verdict": "MAYBE"}}),
    ):
        rejected = run_case(name, payload)
        assert rejected.returncode != 0, payload
        assert "advisory" in rejected.stderr


def test_only_the_pass_cell_sets_outputs_stable_manual_consumes(tmp_path):
    record = next(step for step in _integration()["steps"] if step.get("id") == "record")
    assert record["uses"] == "$/.github/actions/system-test"
    assert record["with"]["step"] == "record"
    manual = yaml.safe_load(WORKFLOW.read_text())["jobs"]["stable-manual"]
    download = next(
        step for step in manual["steps"]
        if step.get("name") == "Download the integration report"
    )
    copy = next(
        step for step in manual["steps"]
        if step.get("name") == "Copy the integration report into the manual"
    )
    assert download["with"]["name"] == "${{ needs.integration.outputs.report-name }}"
    assert copy["env"]["EXPECTED_VERDICT"] == "${{ needs.integration.outputs.verdict }}"

    def recorded(mock, verdict):
        output = tmp_path / f"{mock}.out"
        subprocess.run(
            ["bash", str(ACTION_DIR / "run.sh")],
            check=True,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "ACTION_PATH": str(ACTION_DIR),
                "INPUT_STEP": "record",
                "MOCK": mock,
                "LABEL": "integration",
                "PREFIX": "integration",
                "CANDIDATE_ARTIFACT": "",
                "VERDICT": verdict,
                "RUN_ID": "run-1",
                "EXPECTED_VERIFIER": "11.2.0",
                "WHEEL_NAME": "",
                "WHEEL_SHA256": "",
                "JOB_STATUS": "success",
                "GITHUB_OUTPUT": str(output),
                "GITHUB_RUN_ID": "100",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_STEP_SUMMARY": str(tmp_path / f"{mock}.summary"),
                "IMAGE": "unused",
                "RESULTS_ARTIFACT": "results",
            },
        )
        return output.read_text() if output.exists() else ""

    passed = recorded("pass", "PASS")
    assert "report-name=livingproof-report-100-1" in passed
    assert "verdict=PASS" in passed
    for mock, verdict in (("fail", "FAIL"), ("advisory", "INCONCLUSIVE")):
        text = recorded(mock, verdict)
        assert "report-name=" not in text, mock
        assert "verdict=" not in text, mock


def test_integration_stages_with_the_image_adapter():
    text = _job_text("integration")
    assert "uses: Living-Proof-Labs/livingproof-results-github-actions@" not in text
    assert "livingproof results-github-actions stage" in text
    assert '--source "$RUNNER_TEMP/integration-results-${MOCK}"' in text
    assert '--output "$RUNNER_TEMP/integration-stage-${MOCK}"' in text
    steps = _integration()["steps"]
    upload = next(step for step in steps if step.get("id") == "upload-results")
    report = next(
        step for step in steps
        if step.get("uses", "").startswith("Living-Proof-Labs/report-action@"))
    assert report["with"]["target"] == (
        "${{ github.repository }}#${{ steps." + upload["id"] + ".outputs.artifact-id }}")
    summaries = [
        step for step in steps
        if step.get("name") == "Record the image results adapter version"
    ]
    assert len(summaries) == 1
    assert "livingproof results-github-actions --version" in summaries[0]["run"]
    assert "GITHUB_STEP_SUMMARY" in summaries[0]["run"]
    stage = next(step for step in steps if step.get("name") == "Stage the verification results")
    assert "continue-on-error" not in stage
    assert "|| true" not in stage["run"]
    assert upload["with"]["if-no-files-found"] == "error"


def test_integration_matrix_artifacts_are_unique_per_case():
    job = yaml.safe_load(SYSTEM_TEST.read_text())["jobs"]["system-test"]
    steps = job["steps"]
    verify = next(step for step in steps if step.get("id") == "verify")
    results = next(step for step in steps if step.get("id") == "upload-results")
    report = next(
        step for step in steps
        if step.get("uses", "").startswith("Living-Proof-Labs/report-action@"))
    upload = next(step for step in steps if step.get("name") == "Upload the case report")
    assert verify["with"]["output"] == "${{ runner.temp }}/integration-results-${{ matrix.mock }}"
    assert results["with"]["path"] == "${{ runner.temp }}/integration-stage-${{ matrix.mock }}"
    assert results["with"]["name"] == (
        "${{ inputs.artifact-prefix }}-results-${{ matrix.mock }}-${{ github.run_id }}-${{ github.run_attempt }}")
    assert report["if"] == "matrix.mock == 'pass' && inputs.candidate-artifact == ''"
    assert report["with"]["output"] == "${{ runner.temp }}/integration-report-${{ matrix.mock }}"
    # hashFiles() only sees GITHUB_WORKSPACE, never runner.temp, so gating on it silently
    # skipped every fail and advisory report upload. Gate on the assemble step instead.
    assert "hashFiles" not in upload["if"]
    assert upload["if"] == "always() && steps.assemble.outcome == 'success'"
    assemble = next(step for step in steps if step.get("id") == "assemble")
    assert assemble["if"] == "always() && steps.verify.outputs.run_id != '' && (matrix.mock != 'pass' || inputs.candidate-artifact != '')"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["path"] == "${{ runner.temp }}/integration-report-${{ matrix.mock }}"
    assert upload["with"]["name"] == (
        "${{ inputs.artifact-prefix }}-report-${{ matrix.mock }}-${{ github.run_id }}-${{ github.run_attempt }}")


ROOT_DIGEST = "ab" * 32
DEV_DIGEST = "cd" * 32
TAG = "v9.8.7"
VERSION = "9.8.7"
IMAGE = f"ghcr.io/living-proof-labs/livingproof@sha256:{ROOT_DIGEST}"
RUN_ID = "456"
ATTEMPT = "1"
SHA = "a" * 40
REPO_ID = "1463868453"


def _on(text):
    loaded = yaml.safe_load(text)
    return loaded[True] if True in loaded else loaded["on"]


def _notes(reference):
    parts = []
    for arch in ("amd64", "arm64"):
        parts.append(
            f"## Verified containers: linux/{arch}\n\n"
            "These are registry manifest digests, not local image IDs.\n\n"
            "### development\n\n"
            "```sh\n"
            f"docker pull --platform linux/{arch} "
            f"ghcr.io/living-proof-labs/livingproof@sha256:{DEV_DIGEST}\n"
            "```\n\n"
            "### root\n\n"
            "```sh\n"
            f"docker pull --platform linux/{arch} {reference}\n"
            f"docker run --rm --platform linux/{arch} {reference} --help\n"
            "```\n"
        )
    return "\n".join(parts)


def _workflow_job(name, conclusion, **extra):
    return {
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "run_id": int(RUN_ID),
        "run_attempt": int(ATTEMPT),
        "head_sha": SHA,
        **extra,
    }


def _release_jobs(release="success", publish="success"):
    return [
        _workflow_job("release / release", release),
        _workflow_job("manifest", "success"),
        _workflow_job("registry-consumption (amd64, ubuntu-24.04)", "success"),
        _workflow_job("registry-consumption (arm64, ubuntu-24.04-arm)", "success"),
        _workflow_job("publish", publish, steps=[{
            "name": published_image.PUBLIC_ASSETS,
            "status": "completed",
            "conclusion": "success" if publish == "success" else publish,
        }]),
    ]


def _git(*args):
    if args == ("merge-base", "--is-ancestor", SHA, "HEAD"):
        return ""
    if args == ("tag", "--points-at", SHA):
        return TAG
    if args == ("rev-parse", "--verify", f"refs/tags/{TAG}^{{commit}}"):
        return SHA
    raise AssertionError(args)


def _resolve(jobs, body=None, conclusion="success", command=_git, draft=False, total=None):
    if body is None:
        body = _notes(IMAGE)
    run = {
        "id": int(RUN_ID),
        "head_sha": SHA,
        "head_branch": "main",
        "head_repository": {"full_name": published_image.REPO, "id": int(REPO_ID)},
        "path": published_image.VERIFY,
        "event": "push",
        "status": "completed",
        "conclusion": conclusion,
        "run_attempt": int(ATTEMPT),
    }
    record = {"tag_name": TAG, "draft": draft, "prerelease": False, "body": body}

    def request(path):
        run_path = f"actions/runs/{RUN_ID}/attempts/{ATTEMPT}"
        jobs_path = f"{run_path}/jobs?per_page=100"
        if path == run_path:
            return run
        if path == jobs_path:
            return {"total_count": len(jobs) if total is None else total, "jobs": jobs}
        if path == f"releases/tags/{TAG}":
            return record
        raise AssertionError(path)

    return published_image.resolve(RUN_ID, ATTEMPT, SHA, REPO_ID, request, command)


def _gate_program():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]
    script = next(
        step["run"] for step in job["steps"]
        if step.get("name") == "Require complete successful verification evidence")
    return script.split("<<'PYTHON'\n", 1)[1].rsplit("\nPYTHON", 1)[0]


def _gate(event, skips, integration="success"):
    needs = {
        "verify": {"result": "success"},
        "development": {"result": "success"},
        "integration": {"result": integration},
        "default-image": {"result": "success"},
    }
    return subprocess.run(
        ["python3", "-c", _gate_program()],
        capture_output=True, text=True,
        env={
            "NEEDS_JSON": json.dumps(needs),
            "ALLOWED_SKIPS": skips,
            "GITHUB_EVENT_NAME": event,
        },
    )


def test_published_image_follows_release_without_gating_it():
    text = PUBLISHED.read_text()
    loaded = yaml.safe_load(text)
    jobs = loaded["jobs"]
    trigger = _on(text)
    assert trigger["workflow_run"]["workflows"] == ["Verify, package and release"]
    assert trigger["workflow_run"]["types"] == ["completed"]
    assert trigger["workflow_run"]["branches"] == ["main"]
    assert set(trigger) == {"workflow_run"}
    resolve = jobs["resolve"]
    assert "github.event.workflow_run.conclusion == 'success'" in resolve["if"]
    assert "github.event.workflow_run.path == '.github/workflows/verify.yml'" in resolve["if"]
    step = next(item for item in resolve["steps"] if item.get("id") == "resolve")
    assert step["run"].strip() == "python3 -m tools.published_image resolve"
    assert step["env"]["VERIFY_RUN_ID"] == "${{ github.event.workflow_run.id }}"
    assert step["env"]["VERIFY_RUN_ATTEMPT"] == "${{ github.event.workflow_run.run_attempt }}"
    assert step["env"]["SOURCE_SHA"] == "${{ github.event.workflow_run.head_sha }}"
    assert "||" not in step["env"]["SOURCE_SHA"]
    checkout = next(
        item for item in resolve["steps"]
        if str(item.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["fetch-tags"] is True
    assert checkout["with"]["fetch-depth"] == 0
    assert "ref" not in checkout["with"]
    job = jobs["published-image"]
    assert _needs(job) == ["resolve"]
    assert job["if"] == "needs.resolve.result == 'success' && needs.resolve.outputs.image != ''"
    assert job["env"]["IMAGE"] == "${{ needs.resolve.outputs.image }}"
    assert job["env"]["VERSION"] == "${{ needs.resolve.outputs.version }}"
    assert "||" not in job["env"]["IMAGE"]
    assert "||" not in job["env"]["VERSION"]
    assert "container" not in job
    image_checkout = next(
        item for item in job["steps"] if str(item.get("uses", "")).startswith("actions/checkout@"))
    assert image_checkout["with"]["ref"] == "${{ github.event.workflow_run.head_sha }}"
    verify_jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert "published-image" not in verify_jobs
    assert "published-image" not in _needs(verify_jobs["publish"])
    assert "published-image" not in _needs(verify_jobs["consume-public"])
    for name in RELEASE_CLOSURE:
        assert "published-image" not in _needs(verify_jobs[name])
    assert "published-image" not in _needs(verify_jobs["verification-gate"])
    assert loaded["permissions"] == {}
    for item in jobs.values():
        assert item["permissions"]["contents"] == "read"
        assert item["permissions"]["actions"] == "read"
        assert set(item["permissions"]) == {"contents", "actions"}
    for name in ("resolve", "published-image"):
        matches = list(USES.finditer(_job_text(name, PUBLISHED)))
        assert matches
        for match in matches:
            assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), match.group(0)
            assert re.fullmatch(r"v\d+\.\d+\.\d+", match["tag"] or ""), match.group(0)


def test_published_image_runs_the_shared_shim_by_digest():
    text = _job_text("published-image", PUBLISHED)
    assert "bash .github/actions/system-test/image_cli_shim.sh" in text
    assert "step: setup-shim" in _job_text("integration")
    assert list(ROOT.rglob("*cli_shim.sh")) == [ACTION_DIR / "image_cli_shim.sh"]
    assert "IMAGE=ghcr.io/living-proof-labs/livingproof:${{" not in text
    assert "livingproof:$VERSION" not in text
    shim = (ACTION_DIR / "image_cli_shim.sh").read_text()
    assert '-v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE:ro"' in shim
    assert "-e GH_TOKEN" in shim
    assert "GITHUB_TOKEN" not in shim
    job = yaml.safe_load(PUBLISHED.read_text())["jobs"]["published-image"]
    assert "GITHUB_TOKEN" not in job.get("env", {})


def test_published_image_pins_the_pull_to_a_sha256_digest():
    job = yaml.safe_load(PUBLISHED.read_text())["jobs"]["published-image"]
    pull = next(
        step for step in job["steps"]
        if step.get("name") == "Pull the published image by digest")
    script = pull["run"]
    assert 'docker pull "$IMAGE"' in script
    assert "ghcr.io/living-proof-labs/livingproof@sha256:*)" in script
    assert '[[ "$digest" =~ ^[0-9a-f]{64}$ ]]' in script
    record = next(step for step in job["steps"] if step.get("name") == "Record the published image")
    assert "ghcr.io/living-proof-labs/livingproof@sha256:*)" in record["run"]


def test_published_image_never_pulls_latest():
    for name in ("resolve", "published-image"):
        text = _job_text(name, PUBLISHED)
        assert ":latest" not in text
        pulls = [line.strip() for line in text.splitlines() if "docker pull" in line]
        assert all(line == 'docker pull "$IMAGE"' for line in pulls)
    assert [line.strip() for line in _job_text("published-image", PUBLISHED).splitlines()
            if "docker pull" in line] == ['docker pull "$IMAGE"']


def test_pypi_handoff_does_not_depend_on_published_image():
    verify = WORKFLOW.read_text()
    assert "published-image" not in verify
    dispatch = DISPATCH.read_text()
    assert "published-image" not in dispatch
    assert 'workflows: ["Verify, package and release"]' in dispatch
    assert "github.event.workflow_run.conclusion == 'success'" in dispatch
    handoff = (ROOT / "tools/pypi_handoff.py").read_text()
    assert "published-image" not in handoff
    assert "sleep" not in handoff
    assert "sleep" not in dispatch
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        document = yaml.safe_load(path.read_text())
        for job in document["jobs"].values():
            assert "published-image" not in _needs(job)


def test_verification_gate_stays_fail_closed_without_published_image():
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]
    assert _needs(gate) == [
        "verify", "development", "integration", "default-image", "sync-raised-floor",
        "system-test-overlay",
    ]
    assert gate["env"]["ALLOWED_SKIPS"] == "{}"
    assert "published-image" not in _gate_program()
    skips = gate["env"]["ALLOWED_SKIPS"]
    assert _gate("push", skips).returncode == 0
    failed = _gate("push", skips, integration="failure")
    assert failed.returncode != 0
    assert "integration" in failed.stderr
    cancelled = _gate("push", skips, integration="cancelled")
    assert cancelled.returncode != 0
    assert "integration" in cancelled.stderr


def test_missing_release_job_fails_closed():
    jobs = [job for job in _release_jobs() if job["name"] != "release / release"]
    with pytest.raises(ValueError, match="exactly one release job"):
        _resolve(jobs)


def test_release_job_from_another_commit_fails_closed():
    jobs = _release_jobs()
    jobs[0]["head_sha"] = "b" * 40
    with pytest.raises(ValueError, match="does not belong"):
        _resolve(jobs)


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_release_failure_or_cancellation_fails_closed(conclusion):
    with pytest.raises(ValueError, match="Release job did not succeed"):
        _resolve(_release_jobs(release=conclusion))


def test_skipped_release_does_not_resolve_an_image():
    def command(*args):
        raise AssertionError(args)

    assert _resolve(_release_jobs(release="skipped"), command=command) == ("", "")


def test_publish_skipped_does_not_resolve_an_image():
    def command(*args):
        raise AssertionError(args)

    assert _resolve(_release_jobs(publish="skipped"), command=command) == ("", "")


def test_published_release_uses_the_root_manifest_digest():
    assert _resolve(_release_jobs()) == (IMAGE, VERSION)


def test_unsuccessful_verify_run_fails_closed():
    with pytest.raises(ValueError, match="must have succeeded"):
        _resolve(_release_jobs(), conclusion="failure")


def test_incomplete_job_list_fails_closed():
    jobs = _release_jobs()
    with pytest.raises(ValueError, match="Incomplete workflow job response"):
        _resolve(jobs, total=len(jobs) + 1)


def test_draft_release_fails_closed():
    with pytest.raises(ValueError, match="draft"):
        _resolve(_release_jobs(), draft=True)


@pytest.mark.parametrize("reference", [
    "ghcr.io/living-proof-labs/livingproof:latest",
    "ghcr.io/living-proof-labs/livingproof:9.8.7",
])
def test_root_digest_rejects_a_tag_or_latest(reference):
    with pytest.raises(ValueError, match="not pinned by manifest digest"):
        published_image.root_image(_notes(reference))


def test_root_digests_must_agree():
    other = "ghcr.io/living-proof-labs/livingproof@sha256:" + "ef" * 32
    body = _notes(IMAGE).replace(f"linux/arm64 {IMAGE}", f"linux/arm64 {other}")
    with pytest.raises(ValueError, match="Root manifest digests disagree"):
        published_image.root_image(body)


def test_development_digest_is_not_the_root_image():
    body = _notes(IMAGE).replace("### root", "### extra")
    with pytest.raises(ValueError, match="both root manifest digests"):
        published_image.root_image(body)


def test_published_image_rerun_does_not_touch_the_pypi_handoff():
    for path in (ROOT / "docs/verification.md", ROOT / ".github/PAGES.md"):
        text = path.read_text()
        assert "Re-run all jobs" in text
        assert "PyPI handoff" in text


def test_verification_report_nav_link_is_relative():
    page = (ROOT / "docs/site/verification-report.md").read_text()
    guide = (ROOT / "docs/verification.md").read_text()
    absolute = "https://docs.livingprooflabs.com/livingproof/verification-report"
    assert absolute not in page
    assert absolute not in guide
    assert "](verification-report/index.html)" in page
    assert "](../verification-report/index.html)" in guide


def test_shim_runs_image_with_same_path_mounts(tmp_path):
    workspace = tmp_path / "workspace"
    runner = tmp_path / "runner"
    workspace.mkdir()
    runner.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "docker-args"
    github_path = tmp_path / "github-path"
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\nprintf \'%s\\0\' "$@" > "$DOCKER_RECORD"\n')
    docker.chmod(0o755)
    image = "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64"
    env = {
        **os.environ,
        "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
        "IMAGE": image,
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "GITHUB_PATH": str(github_path),
        "DOCKER_RECORD": str(record),
    }
    env.pop("GITHUB_OUTPUT", None)
    subprocess.run(["bash", str(ACTION_DIR / "image_cli_shim.sh")], check=True, env=env)
    bindir = runner / "image-bin"
    assert github_path.read_text().splitlines() == [str(bindir)]
    resolved = subprocess.run(
        ["bash", "-c", "command -v livingproof"],
        check=True,
        capture_output=True,
        text=True,
        env={**env, "PATH": str(bindir) + os.pathsep + env["PATH"]},
    )
    assert resolved.stdout.strip() == str(bindir / "livingproof")
    forwarded = ["verifier", "run", "--config", "cfg.json", "--output", "out dir"]
    subprocess.run(["livingproof", *forwarded], check=True, env={
        **env, "PATH": str(bindir) + os.pathsep + env["PATH"]})
    recorded = [part.decode() for part in record.read_bytes().split(b"\0") if part]
    user = f"{os.getuid()}:{os.getgid()}"
    assert recorded == [
        "run", "--rm", "-i", "--user", user,
        "-e", "HOME=/tmp",
        "-e", "GH_TOKEN",
        "-e", "LIVINGPROOF_VERIFIER_CONFIG",
        "-e", "LIVINGPROOF_VERIFIER_OUTPUT",
        "-e", "LIVINGPROOF_VERIFIER_EVALUATOR",
        "-e", "LIVINGPROOF_VERIFIER_SCENARIO",
        "-e", "LIVINGPROOF_VERIFIER_ROBOT",
        "-e", "LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT",
        "-e", "LIVINGPROOF_VERIFIER_SIM",
        "-e", "LIVINGPROOF_VERIFIER_MEDIA",
        "-e", "LIVINGPROOF_VERIFIER_RESULT_FILE",
        "-e", "LIVINGPROOF_VERIFIER_COMMIT",
        "-e", "LIVINGPROOF_VERIFIER_CI_RUN_URL",
        "-e", "GITHUB_OUTPUT",
        "-v", f"{workspace}:{workspace}:ro",
        "-v", f"{runner}:{runner}",
        "-w", os.getcwd(),
        image,
        *forwarded,
    ]


PINNED_IMAGE = "ghcr.io/living-proof-labs/livingproof:10.0.2@sha256:" + "ab" * 32


def _docker_args_from_setup_shim(tmp_path, image, ambient_ref=None):
    """Call the setup-shim step as system-test.yml does, run the command it wrote, return docker's args."""
    workspace = tmp_path / "workspace"
    runner = tmp_path / "runner"
    bin_dir = tmp_path / "bin"
    for folder in (workspace, runner, bin_dir):
        folder.mkdir()
    record = tmp_path / "docker-args"
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\nprintf \'%s\\0\' "$@" > "$DOCKER_RECORD"\n')
    docker.chmod(0o755)
    github_env = tmp_path / "github-env"
    github_path = tmp_path / "github-path"
    step = _action_step("system-test", "setup-shim")
    context = _workflow_context({}, steps={"candidate": {"outputs": {"image": image}}})
    env = {
        **os.environ,
        **_action_env(step, context),
        "ACTION_PATH": str(ACTION_DIR),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "GITHUB_ENV": str(github_env),
        "GITHUB_PATH": str(github_path),
        "DOCKER_RECORD": str(record),
    }
    env.pop("LIVINGPROOF_IMAGE_REF", None)
    subprocess.run(["bash", str(ACTION_DIR / "run.sh")], check=True, env=env)
    # GitHub puts what the step wrote to GITHUB_ENV and GITHUB_PATH into the later steps.
    later = {
        **os.environ,
        "PATH": f"{runner / 'image-bin'}{os.pathsep}{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "DOCKER_RECORD": str(record),
        **dict(line.split("=", 1) for line in github_env.read_text().splitlines()),
    }
    if ambient_ref is not None:
        later["LIVINGPROOF_IMAGE_REF"] = ambient_ref
    subprocess.run(["livingproof", "verifier", "run"], check=True, env=later)
    return [part.decode() for part in record.read_bytes().split(b"\0") if part]


@pytest.mark.parametrize(
    "image",
    [
        PINNED_IMAGE,
        # The published-image integration runs the image by digest alone, with no tag.
        "ghcr.io/living-proof-labs/livingproof@sha256:" + "cd" * 32,
    ],
)
def test_a_digest_pinned_image_reaches_the_container_as_its_reference(tmp_path, image):
    """The verifier records provenance.image.ref from LIVINGPROOF_IMAGE_REF inside the container."""
    recorded = _docker_args_from_setup_shim(tmp_path, image)
    ref_at = recorded.index(f"LIVINGPROOF_IMAGE_REF={image}")
    assert recorded[ref_at - 1] == "-e"
    assert recorded[-3:] == [image, "verifier", "run"]


@pytest.mark.parametrize(
    "image",
    [
        # The in-run image archive and a candidate image committed in the job have no digest.
        "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64",
        "livingproof-system-test:pass-123-1",
        # A digest that is not a full lowercase sha256 is not a pinned reference.
        "ghcr.io/living-proof-labs/livingproof:10.0.2@sha256:abc",
        "ghcr.io/living-proof-labs/livingproof:10.0.2@sha256:" + "AB" * 32,
    ],
)
def test_an_image_with_no_known_digest_gets_no_reference_and_no_stale_one(tmp_path, image):
    recorded = _docker_args_from_setup_shim(tmp_path, image, ambient_ref=PINNED_IMAGE)
    assert not [arg for arg in recorded if arg.startswith("LIVINGPROOF_IMAGE_REF")]
    assert PINNED_IMAGE not in recorded


# Provenance pass-through (Rivet's ruling, 2026-12-14). verify-action sets these from the
# workflow; the verifier records them as provenance.commit and provenance.ci_run_url.
_PROVENANCE_ENV = {
    "LIVINGPROOF_VERIFIER_COMMIT": "1" * 40,
    "LIVINGPROOF_VERIFIER_CI_RUN_URL": "https://github.com/Living-Proof-Labs/example/actions/runs/123",
}
# A docker stand-in that writes the environment the container would get: docker passes
# "-e NAME" as the caller's NAME when it is set, and nothing when it is not.
_ENV_DOCKER = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
seen = []
for flag, value in zip(args, args[1:]):
    if flag != "-e":
        continue
    name, sep, given = value.partition("=")
    if sep:
        seen.append(f"{name}={given}")
    elif name in os.environ:
        seen.append(f"{name}={os.environ[name]}")
with open(os.environ["DOCKER_RECORD"], "w") as record:
    record.write("\\n".join(seen))
"""


def _container_env_from_shim(tmp_path, caller_env):
    workspace = tmp_path / "workspace"
    runner = tmp_path / "runner"
    bin_dir = tmp_path / "bin"
    for folder in (workspace, runner, bin_dir):
        folder.mkdir()
    record = tmp_path / "container-env"
    docker = bin_dir / "docker"
    docker.write_text(_ENV_DOCKER)
    docker.chmod(0o755)
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("LIVINGPROOF_")},
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "IMAGE": "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64",
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "GITHUB_PATH": str(tmp_path / "github-path"),
        "DOCKER_RECORD": str(record),
    }
    env.pop("GITHUB_OUTPUT", None)
    subprocess.run(["bash", str(ACTION_DIR / "image_cli_shim.sh")], check=True, env=env)
    later = {**env, **caller_env, "PATH": f"{runner / 'image-bin'}{os.pathsep}{env['PATH']}"}
    subprocess.run(["livingproof", "verifier", "run"], check=True, env=later)
    return dict(line.split("=", 1) for line in record.read_text().splitlines() if line)


def test_the_shim_passes_the_commit_and_ci_run_url_into_the_container(tmp_path):
    container = _container_env_from_shim(tmp_path, _PROVENANCE_ENV)
    for name, value in _PROVENANCE_ENV.items():
        assert container[name] == value


def test_the_shim_passes_no_commit_or_ci_run_url_the_caller_did_not_set(tmp_path):
    container = _container_env_from_shim(tmp_path, {})
    assert not set(_PROVENANCE_ENV) & set(container)


# verify-action's media input (on by default) reaches the verifier as LIVINGPROOF_VERIFIER_MEDIA,
# and verifier 17 also reads LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT; both must reach the container.
@pytest.mark.parametrize(("name", "value"), [
    ("LIVINGPROOF_VERIFIER_MEDIA", "true"),
    ("LIVINGPROOF_VERIFIER_MEDIA", "false"),
    ("LIVINGPROOF_VERIFIER_MEDIA", ""),
    ("LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT", "12.5"),
])
def test_the_shim_passes_the_media_and_robot_timeout_settings_into_the_container(
        tmp_path, name, value):
    container = _container_env_from_shim(tmp_path, {name: value})
    assert container[name] == value


def test_the_shim_passes_no_media_or_robot_timeout_the_caller_did_not_set(tmp_path):
    container = _container_env_from_shim(tmp_path, {})
    assert not {"LIVINGPROOF_VERIFIER_MEDIA", "LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT"} & set(container)


def test_the_shim_forwards_github_output_and_result_file_into_the_container(tmp_path):
    runner_output = tmp_path / "runner" / "_runner_file_commands" / "set_output"
    caller_env = {
        "GITHUB_OUTPUT": str(runner_output),
        "LIVINGPROOF_VERIFIER_RESULT_FILE": str(tmp_path / "runner" / "result.json"),
    }
    container = _container_env_from_shim(tmp_path, caller_env)
    assert container["GITHUB_OUTPUT"] == str(runner_output)
    assert container["LIVINGPROOF_VERIFIER_RESULT_FILE"] == caller_env["LIVINGPROOF_VERIFIER_RESULT_FILE"]


def test_the_shim_passes_no_github_output_the_caller_did_not_set(tmp_path):
    container = _container_env_from_shim(tmp_path, {})
    assert "GITHUB_OUTPUT" not in container


@pytest.mark.parametrize("location", ["runner_temp", "outside_temp", "workspace"])
def test_shim_mounts_github_output_rw_when_outside_runner_temp_or_in_workspace(tmp_path, location):
    workspace = tmp_path / "workspace"
    runner = tmp_path / "runner"
    bin_dir = tmp_path / "bin"
    for folder in (workspace, runner, bin_dir):
        folder.mkdir()
    record = tmp_path / "docker-args"
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\nprintf \'%s\\0\' "$@" > "$DOCKER_RECORD"\n')
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "IMAGE": "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64",
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "GITHUB_PATH": str(tmp_path / "github-path"),
        "DOCKER_RECORD": str(record),
    }
    env.pop("GITHUB_OUTPUT", None)
    subprocess.run(["bash", str(ACTION_DIR / "image_cli_shim.sh")], check=True, env=env)
    if location == "runner_temp":
        output_path = runner / "_runner_file_commands" / "set_output"
    elif location == "outside_temp":
        output_path = tmp_path / "external" / "github-output"
    else:
        output_path = workspace / "github-output"
    subprocess.run(
        ["livingproof", "verifier", "run"],
        check=True,
        env={
            **env,
            "PATH": f"{runner / 'image-bin'}{os.pathsep}{env['PATH']}",
            "GITHUB_OUTPUT": str(output_path),
        },
    )
    recorded = [part.decode() for part in record.read_bytes().split(b"\0") if part]
    mounts = [recorded[i + 1] for i, arg in enumerate(recorded) if arg == "-v"]
    assert f"{workspace}:{workspace}:ro" in mounts
    assert f"{runner}:{runner}" in mounts
    if location == "runner_temp":
        assert mounts == [f"{workspace}:{workspace}:ro", f"{runner}:{runner}"]
    else:
        assert output_path.is_file()
        assert mounts[-1] == f"{output_path.resolve()}:{output_path.resolve()}"


# The simulator cells (#294). Both workflows pass `sim: mock` next to `robot: mock` and
# fail unless run.json records the simulator and its observation artifact.
def _job_steps(path, name):
    return yaml.safe_load(path.read_text())["jobs"][name]["steps"]


def test_verdict_gates_call_the_sim_check_script():
    gate = _verdict_gate()
    assert gate["uses"] == "$/.github/actions/system-test"
    assert gate["with"]["step"] == "verify-verdict"
    published = next(step for step in _job_steps(PUBLISHED, "published-image")
                     if step.get("name") == "Require a recorded PASS")
    assert 'python3 .github/actions/system-test/check_sim_run.py "$RUN_JSON" --name mock' in published["run"]
    assert "continue-on-error" not in published
    assert "|| true" not in published["run"]


def test_summary_prints_the_simulator_and_its_package_version():
    record = next(step for step in _integration()["steps"]
                  if step.get("id") == "record")
    assert record["uses"] == "$/.github/actions/system-test"
    assert record["with"]["step"] == "record"
    assert record["with"]["run-json"] == "${{ steps.verify.outputs.run_json }}"
    system_test_py = (ACTION_DIR / "system_test.py").read_text()
    assert '"livingproof-sim"' in system_test_py
    assert "GITHUB_STEP_SUMMARY" in system_test_py


def test_in_run_image_lists_the_mock_simulator():
    step = next(step for step in _integration()["steps"]
                if step.get("id") == "descriptor")
    assert step["uses"] == "$/.github/actions/system-test"
    assert step["with"]["step"] == "check-image"
    assert "continue-on-error" not in step


def test_integration_fixture_names_a_world_for_the_simulator():
    config = json.loads((ACTION_DIR / "config.json").read_text())
    assert config["trial"]["world"] == {"id": "hallway-open", "version": "0.1.0"}


def test_gate_rejects_a_run_without_the_simulator(tmp_path):
    ok = _run_gate("PASS", "PASS", _write_run(tmp_path / "ok", "PASS"))
    assert ok.returncode == 0, ok.stderr
    missing = _run_gate("PASS", "PASS", _write_run(tmp_path / "bare", "PASS", simulator=None))
    assert missing.returncode != 0
    assert "provenance.simulator" in missing.stderr
    no_file = _run_gate("PASS", "PASS", _write_run(tmp_path / "none", "PASS", observation=False))
    assert no_file.returncode != 0
    assert "sim-observations.mcap" in no_file.stderr


def _external_caller_problems(workflow_text):
    problems = []
    doc = yaml.safe_load(workflow_text)
    steps = [step for job in doc["jobs"].values() for step in job["steps"]]
    for step in steps:
        uses = str(step.get("uses", ""))
        if uses.startswith("actions/checkout"):
            problems.append("uses-checkout")
        if uses.startswith("./.github/actions/"):
            problems.append("caller-relative-action")
        run = step.get("run") or ""
        if re.search(r"(?<![_a-zA-Z0-9/])tools/", run):
            problems.append(f"caller-tools-path:{step.get('name') or step.get('id')}")
    verify_step = next((s for s in steps if s.get("id") == "verify"), None)
    if (verify_step or {}).get("with", {}).get("config") != (
        "${{ steps.stage-inputs.outputs.config || steps.stage-config.outputs.config-path }}"
    ):
        problems.append("unstaged-config-path")
    return problems


def test_system_test_uses_workflow_relative_composite_action_without_checkout():
    text = SYSTEM_TEST.read_text()
    assert _external_caller_problems(text) == []
    reverted_rel = text.replace("uses: $/.github/actions/system-test", "uses: ./.github/actions/system-test", 1)
    assert "caller-relative-action" in _external_caller_problems(reverted_rel)
    reverted_cfg = text.replace(
        "config: ${{ steps.stage-inputs.outputs.config || steps.stage-config.outputs.config-path }}",
        "config: tests/fixtures/integration/config.json",
        1,
    )
    assert "unstaged-config-path" in _external_caller_problems(reverted_cfg)


# --- What a caller's inputs become: the workflow's step inputs, then the action's environment. ---
EXPRESSION = re.compile(r"[$][{][{]\s*(.*?)\s*[}][}]")
ACTION_YML = ACTION_DIR / "action.yml"
CALLER = {
    "robot": "g1",
    "sim": "mujoco",
    "inputs-artifact": "caller-inputs",
    "config": "configs/g1.json",
    "evaluators": "evals/a.json evals/b.json",
    "expected-verdict": "PASS",
    "expected-verifier-version": "11.4.0",
    "candidate-artifact": "robot-dist",
}


def _term(term, context):
    term = term.strip()
    if term.startswith("'") and term.endswith("'"):
        return term[1:-1]
    call = re.fullmatch(r"fromJSON\((.*)\)", term)
    if call:
        return json.loads(_term(call[1], context))
    node = context
    for key in term.split("."):
        node = node.get(key, "") if isinstance(node, dict) else ""
    return node


def _evaluate(text, context):
    """Evaluate the expressions the workflow uses: contexts, 'literals', || and fromJSON."""
    def one(expression):
        for term in expression.split("||"):
            value = _term(term, context)
            if value not in ("", None):
                return value
        return ""
    whole = EXPRESSION.fullmatch(text.strip())
    return one(whole[1]) if whole else EXPRESSION.sub(lambda m: str(one(m[1])), text)


def _workflow_context(caller, **extra):
    declared = yaml.safe_load(SYSTEM_TEST.read_text())[True]["workflow_call"]["inputs"]
    inputs = {name: spec.get("default", "") for name, spec in declared.items()}
    inputs.update(caller)
    return {"inputs": inputs, **extra}


def _action_env(step, context):
    """The environment run.sh gets when the workflow calls the action with this step's inputs."""
    action = yaml.safe_load(ACTION_YML.read_text())
    inputs = {name: spec.get("default", "") for name, spec in action["inputs"].items()}
    inputs.update({key: str(_evaluate(str(value), context)) for key, value in step["with"].items()})
    environment = action["runs"]["steps"][0]["env"]
    return {key: str(_evaluate(value, {"inputs": inputs})) for key, value in environment.items()}


def _action_output(name, step_outputs):
    """The value the composite action exposes as an output, given what run.sh wrote."""
    action = yaml.safe_load(ACTION_YML.read_text())
    context = {"steps": {"run": {"outputs": step_outputs}}}
    return _evaluate(action["outputs"][name]["value"], context)


def _action_step(job, name):
    steps = yaml.safe_load(SYSTEM_TEST.read_text())["jobs"][job]["steps"]
    found = [
        step for step in steps
        if str(step.get("uses", "")).endswith(".github/actions/system-test")
        and step["with"]["step"] == name
    ]
    assert len(found) == 1, (job, name)
    return found[0]


def _named_step(job, name):
    steps = yaml.safe_load(SYSTEM_TEST.read_text())["jobs"][job]["steps"]
    return next(step for step in steps if step.get("name") == name)


def _uses_action(step):
    return str(step.get("uses", "")).endswith(".github/actions/system-test")


@pytest.mark.parametrize(
    "job, step, variable, value",
    [
        ("plan", "plan", "SIM", "mujoco"),
        ("plan", "plan", "EXPECTED", "PASS"),
        ("plan", "plan", "IMAGE", "image:base"),
        ("system-test", "prepare-image", "EXPECTED_VERIFIER", "11.4.0"),
        ("system-test", "prepare-image", "CANDIDATE_ARTIFACT", "robot-dist"),
        ("system-test", "check-image", "SIM", "mujoco"),
        ("system-test", "verify-verdict", "SIM", "mujoco"),
        ("system-test", "verify-run", "SIM", "mujoco"),
        ("system-test", "verify-report", "SIM", "mujoco"),
        ("system-test", "record", "SIM", "mujoco"),
        ("system-test", "stage-inputs", "IMAGE", "image:tested"),
        ("system-test", "stage-inputs", "CONFIG", "configs/g1.json"),
        ("system-test", "stage-inputs", "EVALUATORS", "evals/a.json evals/b.json"),
    ],
)
def test_caller_inputs_reach_the_action_steps(job, step, variable, value):
    workflow_step = _action_step(job, step)
    context = _workflow_context(
        CALLER, matrix={"mock": "pass", "verdict": "PASS"},
        steps={"base-image": {"outputs": {"image": "image:base"}},
               "candidate": {"outputs": {"image": "image:tested"}}})
    assert _action_env(workflow_step, context)[variable] == value
    assert _action_env(workflow_step, _workflow_context({}))[variable] != value


def test_caller_inputs_reach_verify_action():
    step = next(
        step for step in yaml.safe_load(SYSTEM_TEST.read_text())["jobs"]["system-test"]["steps"]
        if step.get("id") == "verify")
    staged = {"steps": {"stage-inputs": {"outputs": {
        "config": "/w/system-test-inputs/configs/g1.json",
        "evaluators": "/w/system-test-inputs/evals/a.json /w/system-test-inputs/evals/b.json"}}}}
    called = {key: _evaluate(value, {**_workflow_context(CALLER), **staged})
              for key, value in step["with"].items()}
    assert called["robot"] == "g1"
    assert called["sim"] == "mujoco"
    assert called["config"] == "/w/system-test-inputs/configs/g1.json"
    assert called["evaluators"] == (
        "/w/system-test-inputs/evals/a.json /w/system-test-inputs/evals/b.json")
    mock = {key: _evaluate(value, {**_workflow_context({}), "steps": {
        "stage-config": {"outputs": {"config-path": "/t/config.json"}},
        "descriptor": {"outputs": {"path": "/d/mock.json"}}}}) for key, value in step["with"].items()}
    assert (mock["robot"], mock["sim"]) == ("mock", "mock")
    assert (mock["config"], mock["evaluators"]) == ("/t/config.json", "/d/mock.json")


def test_stage_config_stages_only_the_config_the_verifier_reads(tmp_path):
    """Run the action's stage-config step for real. The fixture config is staged on its own: the
    verifier generates the evidence manifest, so no manifest file travels with it (verifier#89)."""
    env = {**os.environ, "ACTION_PATH": str(ACTION_DIR), "INPUT_STEP": "stage-config",
           "RUNNER_TEMP": str(tmp_path / "temp"), "GITHUB_OUTPUT": str(tmp_path / "output"),
           "MOCK": "pass"}
    done = subprocess.run(["bash", str(ACTION_DIR / "run.sh")], env=env,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    outputs = dict(line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines())
    staged = Path(outputs["config-path"])
    assert json.loads(staged.read_text()) == json.loads((ACTION_DIR / "config.json").read_text())
    assert sorted(path.name for path in staged.parent.iterdir()) == ["config.json"]


def _plan(tmp_path, caller):
    """Run the workflow's plan step for real: run.sh calls the package CLI, as the shim would."""
    shim = tmp_path / "shim"
    shim.mkdir(exist_ok=True)
    (shim / "livingproof").write_text(
        f'#!/bin/sh\nexec {sys.executable} -c "from livingproof.cli import main; main()" "$@"\n')
    (shim / "livingproof").chmod(0o755)
    output = tmp_path / "plan.out"
    output.write_text("")
    environment = _action_env(_action_step("plan", "plan"), _workflow_context(caller))
    subprocess.run(
        ["bash", str(ACTION_DIR / "run.sh")], check=True, capture_output=True, text=True,
        env={**os.environ, **environment, "ACTION_PATH": str(ACTION_DIR),
             "PATH": f"{shim}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)})
    return output.read_text().strip().removeprefix("matrix=")


@pytest.mark.parametrize("caller, cases", [
    ({}, [("pass", "PASS"), ("fail", "FAIL"), ("advisory", "INCONCLUSIVE")]),
    (CALLER, [("pass", "PASS")]),
])
def test_the_cases_that_run_are_the_ones_the_plan_chose(tmp_path, caller, cases):
    matrix = _plan(tmp_path, caller)
    assert json.loads(matrix) == {"include": [{"mock": m, "verdict": v} for m, v in cases]}
    job = yaml.safe_load(SYSTEM_TEST.read_text())["jobs"]["system-test"]
    # What run.sh wrote is what the action exposes to the plan job's output.
    exposed = _action_output("matrix", {"matrix": matrix})
    context = _workflow_context(caller, needs={"plan": {"outputs": {"matrix": exposed}}})
    assert _evaluate(job["strategy"]["matrix"], context) == json.loads(matrix)


def test_plan_is_asked_about_the_callers_simulator(tmp_path):
    """A real simulator with no expected verdict is refused, so the plan saw that simulator."""
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _plan(tmp_path, {"sim": "mujoco"})
    assert "mujoco" in refused.value.stderr


def test_a_callers_config_and_evaluators_reach_verify_action(tmp_path):
    """The caller's artifact is downloaded where the staging step reads it, and staged paths win."""
    workspace = tmp_path / "workspace"
    inputs = workspace / "system-test-inputs"
    (inputs / "configs").mkdir(parents=True)
    (inputs / "evals").mkdir()
    for name in ("configs/g1.json", "evals/a.json", "evals/b.json"):
        (inputs / name).write_text("{}")
    context = _workflow_context(CALLER)
    download = _named_step("system-test", "Download the caller's inputs artifact")
    assert _evaluate(download["with"]["name"], context) == "caller-inputs"
    stage = _action_step("system-test", "stage-inputs")
    environment = _action_env(stage, context)
    assert environment["INPUTS_DIR"] == download["with"]["path"]

    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "livingproof").write_text(
        f'#!/bin/sh\nexec {sys.executable} -c "from livingproof.cli import main; main()" "$@"\n')
    (shim / "livingproof").chmod(0o755)
    output = tmp_path / "stage.out"
    output.write_text("")
    subprocess.run(
        ["bash", str(ACTION_DIR / "run.sh")], check=True, capture_output=True, text=True, cwd=workspace,
        env={**os.environ, **environment, "ACTION_PATH": str(ACTION_DIR),
             "PATH": f"{shim}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)})
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    base = inputs.resolve()
    assert outputs == {
        "config": f"{base}/configs/g1.json",
        "evaluators": f"{base}/evals/a.json {base}/evals/b.json",
    }
    verify = next(
        step for step in yaml.safe_load(SYSTEM_TEST.read_text())["jobs"]["system-test"]["steps"]
        if step.get("id") == "verify")
    exposed = {name: _action_output(name, outputs) for name in ("config", "evaluators")}
    assert exposed == outputs
    staged = {"steps": {"stage-inputs": {"outputs": exposed}}}
    assert _evaluate(verify["with"]["config"], {**context, **staged}) == f"{base}/configs/g1.json"
    assert _evaluate(verify["with"]["evaluators"], {**context, **staged}) == outputs["evaluators"]


def test_staging_a_path_outside_the_downloaded_inputs_fails_the_step(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "system-test-inputs").mkdir(parents=True)
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "livingproof").write_text(
        f'#!/bin/sh\nexec {sys.executable} -c "from livingproof.cli import main; main()" "$@"\n')
    (shim / "livingproof").chmod(0o755)
    output = tmp_path / "stage.out"
    output.write_text("")
    environment = _action_env(
        _action_step("system-test", "stage-inputs"), _workflow_context({**CALLER, "config": "../x.json"}))
    result = subprocess.run(
        ["bash", str(ACTION_DIR / "run.sh")], capture_output=True, text=True, cwd=workspace,
        env={**os.environ, **environment, "ACTION_PATH": str(ACTION_DIR),
             "PATH": f"{shim}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)})
    assert result.returncode != 0
    assert "inputs artifact" in result.stderr


def test_system_test_assembles_case_report_with_always():
    steps = _job_steps(SYSTEM_TEST, "system-test")
    assemble = next(s for s in steps if s.get("id") == "assemble")
    assert assemble["if"].startswith("always() && steps.verify.outputs.run_id != ''")


def test_default_image_job_resolves_the_shared_default_and_gates_verification():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    job = jobs["default-image"]
    assert "default-image" in _needs(jobs["verification-gate"])
    assert job["permissions"] == {"contents": "read"}
    assert "needs" not in job
    runs = [step["run"].strip() for step in job["steps"] if "run" in step]
    assert runs == ["python3 .github/actions/system-test/system_test.py check-default-image"]
    for match in USES.finditer(_job_text("default-image")):
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), match.group(0)


def test_system_test_overlay_covers_all_cases_and_gates_verification():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    job = jobs["system-test-overlay"]
    assert "system-test-overlay" in _needs(jobs["verification-gate"])
    assert job["permissions"] == {"contents": "read"}
    assert _needs(job) == ["verify"]
    prep_steps = [
        step
        for step in job["steps"]
        if step.get("uses") == "./.github/actions/system-test"
        and step.get("with", {}).get("step") == "prepare-image"
    ]
    assert [step["id"] for step in prep_steps] == [
        "overlay-t1",
        "overlay-g1",
        "overlay-go1",
        "overlay-run-integrity",
    ]
    for step in prep_steps:
        assert step["with"]["base-image"] == "${{ steps.base-image.outputs.image }}"
        assert step["with"]["wheel-dir"].startswith("${{ runner.temp }}/overlay-cases/")
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    for case in ("t1", "g1", "go1", "run-integrity"):
        assert f"verify {case} " in runs
    for match in USES.finditer(_job_text("system-test-overlay")):
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), match.group(0)


@pytest.mark.parametrize(
    ("inspect_stdout", "inspect_rc", "expected_prefix"),
    [
        ('["/usr/local/bin/dev-entrypoint.sh"]\n', 0, ["/opt/livingproof/bin/livingproof"]),
        ('[ "/usr/local/bin/dev-entrypoint.sh" ]\n', 0, ["/opt/livingproof/bin/livingproof"]),
        ('["livingproof"]\n', 0, []),
        ('["/tmp/synced-env/bin/livingproof"]\n', 0, []),
        ("null\n", 0, []),
        ("", 1, []),
    ],
)
def test_shim_handles_dev_entrypoint_without_changing_other_images(
    tmp_path, inspect_stdout, inspect_rc, expected_prefix
):
    workspace = tmp_path / "workspace"
    runner = tmp_path / "runner"
    bin_dir = tmp_path / "bin"
    for folder in (workspace, runner, bin_dir):
        folder.mkdir()
    record = tmp_path / "docker-args"
    docker = bin_dir / "docker"
    import shlex

    docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "image" && "${2:-}" == "inspect" ]]; then\n'
        f"  printf '%s' {shlex.quote(inspect_stdout)}\n"
        f"  exit {inspect_rc}\n"
        "fi\n"
        'printf \'%s\\0\' "$@" > "$DOCKER_RECORD"\n'
    )
    docker.chmod(0o755)
    image = "ghcr.io/living-proof-labs/livingproof-gazebo:17.3.5@sha256:" + "ef" * 32
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "IMAGE": image,
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner),
        "GITHUB_PATH": str(tmp_path / "github-path"),
        "DOCKER_RECORD": str(record),
    }
    env.pop("GITHUB_OUTPUT", None)
    subprocess.run(["bash", str(ACTION_DIR / "image_cli_shim.sh")], check=True, env=env)
    forwarded = ["verifier", "run", "--sim", "gazebo"]
    subprocess.run(
        ["livingproof", *forwarded],
        check=True,
        env={**env, "PATH": f"{runner / 'image-bin'}{os.pathsep}{env['PATH']}"},
    )
    recorded = [part.decode() for part in record.read_bytes().split(b"\0") if part]
    assert recorded[-(1 + len(expected_prefix) + len(forwarded)) :] == [
        image,
        *expected_prefix,
        *forwarded,
    ]
