# SPDX-License-Identifier: Apache-2.0
"""The integration job runs pinned actions through the in-run image and does not gate release."""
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
        "-e", "GITHUB_TOKEN",
        "-e", "LIVINGPROOF_VERIFIER_CONFIG",
        "-e", "LIVINGPROOF_VERIFIER_OUTPUT",
        "-e", "LIVINGPROOF_VERIFIER_EVALUATOR",
        "-e", "LIVINGPROOF_VERIFIER_SCENARIO",
        "-e", "LIVINGPROOF_VERIFIER_ROBOT",
        "-e", "LIVINGPROOF_VERIFIER_RESULT_FILE",
        "-v", f"{workspace}:{workspace}",
        "-v", f"{runner}:{runner}",
        "-w", os.getcwd(),
        image,
        *forwarded,
    ]
