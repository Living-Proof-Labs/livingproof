# SPDX-License-Identifier: Apache-2.0
"""The integration job runs pinned actions through the in-run image and does not gate release."""
import json
import os
from pathlib import Path
import re
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows" / "verify.yml"
USES = re.compile(
    r"^\s*-?\s*uses:\s*(?P<action>[\w.-]+/[\w./-]+)@(?P<ref>\S+)(?:\s+#\s*(?P<tag>\S+))?\s*$",
    re.MULTILINE,
)
ACTION_PINS = {
    "Living-Proof-Labs/verify-action": ("a998c2d552b9716b64e3972c5255a054c5d3d719", "v1.1.1"),
    "Living-Proof-Labs/livingproof-results-github-actions": (
        "1484f20c6e078281384b71b542ca188df3e4c808",
        "v2.0.7",
    ),
    "Living-Proof-Labs/report-action": ("e1a6df141d8cfc2be868532e7a6137ff672e17c7", "v1.1.1"),
}
RELEASE_CLOSURE = (
    "release-boundary",
    "release",
    "assets",
    "registry",
    "manifest",
    "publish",
    "consume-public",
    "consume-public-debian",
    "registry-consumption",
    "documentation",
)


def _job_text(name):
    text = WORKFLOW.read_text()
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


def test_actions_use_pinned_shas():
    job = _job_text("integration")
    uses_lines = [line for line in job.splitlines() if re.search(r"\buses:", line)]
    matches = list(USES.finditer(job))
    assert len(matches) == len(uses_lines)
    assert matches
    for match in matches:
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), match.group(0)
    found = {
        match["action"]: (match["ref"], match["tag"])
        for match in matches
        if match["action"].startswith("Living-Proof-Labs/")
    }
    assert found == ACTION_PINS


def test_integration_does_not_gate_release():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert _needs(jobs["integration"]) == ["verify"]
    assert [name for name in RELEASE_CLOSURE if name not in jobs] == []
    for name in RELEASE_CLOSURE:
        assert "integration" not in _needs(jobs[name])
    assert "integration" in _needs(jobs["verification-gate"])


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
    assert text.count("uses: actions/deploy-pages@") == 1
    assert _needs(jobs["documentation"]) == ["stable-manual"]
    assert jobs["integration"]["outputs"]["report-name"] == "${{ steps.record.outputs.report-name }}"


def test_recorded_verdict_gate_fails_the_job():
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["integration"]["steps"]
    matches = [step for step in steps if step.get("name") == "Require a recorded PASS"]
    assert len(matches) == 1
    assert "continue-on-error" not in matches[0]
    assert matches[0]["env"]["EXPECTED"] == "${{ matrix.verdict }}"


def test_integration_matrix_artifacts_are_unique_per_case():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["integration"]
    matrix = job["strategy"]["matrix"]
    assert matrix["mock"] == ["pass", "fail", "advisory"]
    assert {row["mock"]: row["verdict"] for row in matrix["include"]} == {
        "pass": "PASS", "fail": "FAIL", "advisory": "INCONCLUSIVE"}
    steps = job["steps"]
    verify = next(step for step in steps if step.get("id") == "verify")
    stage = next(step for step in steps if step.get("id") == "stage")
    report = next(
        step for step in steps
        if step.get("uses", "").startswith("Living-Proof-Labs/report-action@"))
    upload = next(step for step in steps if step.get("name") == "Upload the case report")
    assert verify["with"]["output"] == "${{ runner.temp }}/integration-results-${{ matrix.mock }}"
    assert stage["with"]["source"] == "${{ runner.temp }}/integration-results-${{ matrix.mock }}"
    assert stage["with"]["artifact-name"] == (
        "integration-results-${{ matrix.mock }}-${{ github.run_id }}-${{ github.run_attempt }}")
    assert report["if"] == "matrix.mock == 'pass'"
    assert report["with"]["output"] == "${{ runner.temp }}/integration-report-${{ matrix.mock }}"
    assert upload["if"] == "matrix.mock != 'pass'"
    assert upload["with"]["path"] == "${{ runner.temp }}/integration-report-${{ matrix.mock }}"
    assert upload["with"]["name"] == (
        "livingproof-report-${{ matrix.mock }}-${{ github.run_id }}-${{ github.run_attempt }}")


def _gate_program():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]
    script = next(
        step["run"] for step in job["steps"]
        if step.get("name") == "Require complete successful verification evidence")
    return script.split("<<'PYTHON'\n", 1)[1].rsplit("\nPYTHON", 1)[0]


def _gate(event, published_result, skips, draft=""):
    needs = {
        "verify": {"result": "success"},
        "development": {"result": "success"},
        "integration": {"result": "success"},
        "published-image": {"result": published_result},
        "release": {
            "result": "success" if draft == "true" else "skipped",
            "outputs": {"draft-created": draft},
        },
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
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    job = jobs["published-image"]
    assert _needs(job) == ["release", "manifest", "registry-consumption"]
    assert job["if"] == "needs.release.outputs.draft-created == 'true'"
    assert "container" not in job
    assert "published-image" not in _needs(jobs["publish"])
    assert "published-image" not in _needs(jobs["consume-public"])
    for name in RELEASE_CLOSURE:
        assert "published-image" not in _needs(jobs[name])
    assert "published-image" in _needs(jobs["verification-gate"])
    matches = list(USES.finditer(_job_text("published-image")))
    assert matches
    for match in matches:
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), match.group(0)
        assert re.fullmatch(r"v\d+\.\d+\.\d+", match["tag"] or ""), match.group(0)


def test_published_image_runs_the_shared_shim_by_digest():
    text = _job_text("published-image")
    assert "bash tools/image_cli_shim.sh" in text
    assert "bash tools/image_cli_shim.sh" in _job_text("integration")
    assert list(ROOT.rglob("*cli_shim.sh")) == [ROOT / "tools" / "image_cli_shim.sh"]
    assert "docker pull" in text
    assert "docker image inspect --format '{{index .RepoDigests 0}}'" in text
    assert 'echo "IMAGE=$pinned" >> "$GITHUB_ENV"' in text
    assert "IMAGE=ghcr.io/living-proof-labs/livingproof:${{" not in text
    shim = (ROOT / "tools" / "image_cli_shim.sh").read_text()
    assert '-v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE:ro"' in shim
    assert "-e GH_TOKEN" in shim
    assert "GITHUB_TOKEN" not in shim


def test_published_image_skip_is_allowed_on_pull_requests_only():
    skips = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]["env"]["ALLOWED_SKIPS"]
    allowed = json.loads(skips)
    assert "published-image" in allowed.get("pull_request", [])
    assert "published-image" in allowed.get("merge_group", [])
    assert "published-image" not in allowed.get("push", [])
    assert _gate("pull_request", "skipped", skips).returncode == 0
    failed = _gate("push", "failure", skips, draft="true")
    assert failed.returncode != 0
    assert "published-image" in failed.stderr


def test_non_release_push_skip_passes_and_release_failure_does_not():
    skips = yaml.safe_load(WORKFLOW.read_text())["jobs"]["verification-gate"]["env"]["ALLOWED_SKIPS"]
    skipped = _gate("push", "skipped", skips, draft="false")
    assert skipped.returncode == 0, skipped.stderr
    for result in ("failure", "cancelled"):
        failed = _gate("push", result, skips, draft="true")
        assert failed.returncode != 0, result
        assert "published-image" in failed.stderr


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
    subprocess.run(["bash", str(ROOT / "tools" / "image_cli_shim.sh")], check=True, env=env)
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
        "-e", "LIVINGPROOF_VERIFIER_RESULT_FILE",
        "-v", f"{workspace}:{workspace}:ro",
        "-v", f"{runner}:{runner}",
        "-w", os.getcwd(),
        image,
        *forwarded,
    ]
