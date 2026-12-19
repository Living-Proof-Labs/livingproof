# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the optional livingproof-gazebo image helper and workflow (#440)."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import gazebo_image  # noqa: E402
AMD64_DEV = "sha256:" + "1" * 64
ROOT_DIGEST = "sha256:" + "2" * 64
SHA = "a" * 40
RUN_ID = "123456"
ATTEMPT = "1"
REPO_ID = "987654"


def _release_body(dev_amd64=AMD64_DEV, dev_arm64=AMD64_DEV):
    return (
        "## Verified containers: linux/amd64\n\n"
        "### development\n\n"
        "```sh\n"
        f"docker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof@{dev_amd64}\n"
        "```\n\n"
        "### root\n\n"
        "```sh\n"
        f"docker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof@{ROOT_DIGEST}\n"
        "```\n\n"
        "## Verified containers: linux/arm64\n\n"
        "### development\n\n"
        "```sh\n"
        f"docker pull --platform linux/arm64 ghcr.io/living-proof-labs/livingproof@{dev_arm64}\n"
        "```\n\n"
        "### root\n\n"
        "```sh\n"
        f"docker pull --platform linux/arm64 ghcr.io/living-proof-labs/livingproof@{ROOT_DIGEST}\n"
        "```\n"
    )


def _job(name, conclusion="success", steps=None):
    return {
        "name": name,
        "run_id": int(RUN_ID),
        "run_attempt": int(ATTEMPT),
        "head_sha": SHA,
        "status": "completed",
        "conclusion": conclusion,
        "steps": steps or [],
    }


def _mock_request(
    release_conclusion="success",
    publish_conclusion="success",
    assets_conclusion="success",
    include_assets=True,
    manifest_conclusion="success",
    amd64_conclusion="success",
    repo_id=REPO_ID,
    head_sha=SHA,
    run_attempt=ATTEMPT,
):
    steps = (
        [
            {
                "name": gazebo_image.PUBLIC_ASSETS,
                "status": "completed",
                "conclusion": assets_conclusion,
            }
        ]
        if include_assets
        else []
    )
    run = {
        "id": int(RUN_ID),
        "run_attempt": int(run_attempt),
        "head_sha": head_sha,
        "head_branch": "main",
        "event": "push",
        "path": gazebo_image.VERIFY,
        "repository": {"full_name": gazebo_image.REPO, "id": int(repo_id)},
        "head_repository": {"full_name": gazebo_image.REPO, "id": int(repo_id)},
        "status": "completed",
        "conclusion": "success",
    }
    jobs = [
        _job("release / release", conclusion=release_conclusion),
        _job("publish", conclusion=publish_conclusion, steps=steps),
        _job("manifest", conclusion=manifest_conclusion),
        _job("registry-consumption (amd64, ubuntu-24.04)", conclusion=amd64_conclusion),
        _job("registry-consumption (arm64, ubuntu-24.04-arm)", conclusion="success"),
    ]
    release = {
        "tag_name": "v17.4.0",
        "draft": False,
        "prerelease": False,
        "body": _release_body(),
    }

    def request(path):
        if path == f"actions/runs/{RUN_ID}/attempts/{ATTEMPT}":
            return run
        if path == f"actions/runs/{RUN_ID}/attempts/{ATTEMPT}/jobs?per_page=100":
            return {"total_count": len(jobs), "jobs": jobs}
        if path == "releases/tags/v17.4.0":
            return release
        raise AssertionError(f"Unexpected API path: {path}")

    return request


def test_development_image_extracts_agreeing_development_digest_not_root():
    image, digest = gazebo_image.development_image(_release_body())
    assert digest == AMD64_DEV
    assert image == f"ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}"


def test_development_image_resets_section_on_h2_heading():
    body = (
        "## Verified containers: linux/amd64\n\n"
        "### development\n\n"
        f"docker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}\n\n"
        "## Stray section\n\n"
        f"docker pull --platform linux/arm64 ghcr.io/living-proof-labs/livingproof@{ROOT_DIGEST}\n"
    )
    with pytest.raises(ValueError, match="both development manifest digests"):
        gazebo_image.development_image(body)


def test_development_image_refuses_bad_bodies():
    other = "sha256:" + "3" * 64
    with pytest.raises(ValueError, match="disagree"):
        gazebo_image.development_image(_release_body(dev_amd64=AMD64_DEV, dev_arm64=other))
    with pytest.raises(ValueError, match="both development manifest digests"):
        gazebo_image.development_image("### root\n")
    with pytest.raises(ValueError, match="missing"):
        gazebo_image.development_image("   ")
    with pytest.raises(ValueError, match="not pinned by manifest digest"):
        gazebo_image.development_image(
            "### development\ndocker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof:17.3.4-development\n"
        )
    duplicate_conflict = (
        "### development\n"
        f"docker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}\n"
        f"docker pull --platform linux/amd64 ghcr.io/living-proof-labs/livingproof@{other}\n"
    )
    with pytest.raises(ValueError, match="disagree"):
        gazebo_image.development_image(duplicate_conflict)


def test_resolve_release_tag_and_latest_validate_records():
    valid = {"tag_name": "v17.3.4", "draft": False, "prerelease": False, "body": _release_body()}
    assert gazebo_image.resolve_release_tag("v17.3.4", request=lambda p: valid) == {
        "image": f"ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}",
        "base_name": "ghcr.io/living-proof-labs/livingproof:17.3.4-development",
        "base_digest": AMD64_DEV,
        "version": "17.3.4",
        "release_tag": "v17.3.4",
    }
    assert gazebo_image.resolve_latest(request=lambda p: valid)["version"] == "17.3.4"
    for bad in (
        {**valid, "draft": True},
        {**valid, "prerelease": True},
        {**valid, "tag_name": "v9.9.9"},
    ):
        with pytest.raises(ValueError):
            gazebo_image.resolve_release_tag("v17.3.4", request=lambda p, b=bad: b)
    for bad_tag in ("latest", "17.3.4", "v17.3", "v01.2.3"):
        with pytest.raises(ValueError, match="Invalid"):
            gazebo_image.resolve_release_tag(bad_tag, request=lambda p: valid)
        with pytest.raises(ValueError, match="Invalid"):
            gazebo_image.resolve_latest(request=lambda p, t=bad_tag: {**valid, "tag_name": t})


def test_resolve_run_happy_path_and_skips():
    def git_cmd(*args):
        if args == ("merge-base", "--is-ancestor", SHA, "HEAD"):
            return ""
        if args == ("tag", "--points-at", SHA):
            return "v17.4.0\n"
        if args == ("rev-parse", "--verify", "refs/tags/v17.4.0^{commit}"):
            return SHA
        raise AssertionError(f"Unexpected git args: {args}")

    assert gazebo_image.resolve_run(
        RUN_ID, ATTEMPT, SHA, REPO_ID, request=_mock_request(), command=git_cmd
    ) == {
        "image": f"ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}",
        "base_name": "ghcr.io/living-proof-labs/livingproof:17.4.0-development",
        "base_digest": AMD64_DEV,
        "version": "17.4.0",
        "release_tag": "v17.4.0",
    }
    assert (
        gazebo_image.resolve_run(
            RUN_ID,
            ATTEMPT,
            SHA,
            REPO_ID,
            request=_mock_request(release_conclusion="skipped"),
            command=git_cmd,
        )
        == {}
    )
    assert (
        gazebo_image.resolve_run(
            RUN_ID,
            ATTEMPT,
            SHA,
            REPO_ID,
            request=_mock_request(publish_conclusion="skipped"),
            command=git_cmd,
        )
        == {}
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"include_assets": False},
        {"assets_conclusion": "failure"},
        {"manifest_conclusion": "failure"},
        {"amd64_conclusion": "failure"},
        {"repo_id": "111"},
        {"head_sha": "b" * 40},
    ],
)
def test_resolve_run_fails_closed(overrides):
    with pytest.raises(ValueError):
        gazebo_image.resolve_run(
            RUN_ID,
            ATTEMPT,
            SHA,
            REPO_ID,
            request=_mock_request(**overrides),
            command=lambda *args: "v17.4.0\n",
        )


def test_resolve_run_fails_when_tag_missing():
    def missing_tag(*args):
        return ""

    with pytest.raises(ValueError):
        gazebo_image.resolve_run(
            RUN_ID, ATTEMPT, SHA, REPO_ID, request=_mock_request(), command=missing_tag
        )


def test_check_absent_enforces_immutability_and_fails_closed():
    ref = f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0"
    arch_ref = f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0-amd64"

    def exists(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout="Manifest: ok", stderr="")

    with pytest.raises(ValueError, match="already exists"):
        gazebo_image.check_absent(ref, runner=exists)

    for stderr in (
        f"ERROR: {ref}: not found",
        "ERROR: manifest unknown: manifest unknown",
        "ERROR: name unknown",
    ):
        gazebo_image.check_absent(
            ref,
            runner=lambda *args, e=stderr, **kwargs: subprocess.CompletedProcess(
                args[0], 1, stdout="", stderr=e
            ),
        )
    gazebo_image.check_absent(
        arch_ref,
        runner=lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 1, stdout="", stderr=f"ERROR: {arch_ref}: not found"
        ),
    )

    for code, stderr in (
        (1, "ERROR: 401 unauthorized"),
        (1, "ERROR: host not found"),
        (1, 'ERROR: builder "default" not found'),
        (127, "docker: command not found"),
    ):
        with pytest.raises(ValueError, match="Could not confirm tag absence"):
            gazebo_image.check_absent(
                ref,
                runner=lambda *args, c=code, e=stderr, **kwargs: subprocess.CompletedProcess(
                    args[0], c, stdout="", stderr=e
                ),
            )

    for bad_ref in (
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:latest",
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:latest-amd64",
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:main",
        "ghcr.io/other-org/livingproof-gazebo:17.4.0",
    ):
        with pytest.raises(ValueError, match="unexpected or moving"):
            gazebo_image.check_absent(bad_ref)


def _inspect_payload(arch="amd64", user="vscode", labels=None):
    return json.dumps(
        [
            {
                "Architecture": arch,
                "Config": {
                    "User": user,
                    "Labels": labels
                    if labels is not None
                    else {
                        "org.opencontainers.image.title": "livingproof-gazebo",
                        "org.opencontainers.image.version": "17.4.0",
                        "org.opencontainers.image.base.name": "ghcr.io/living-proof-labs/livingproof:17.4.0-development",
                        "org.opencontainers.image.base.digest": AMD64_DEV,
                    },
                },
            }
        ]
    )


def test_verify_image_checks_metadata_and_runs_offline_probe():
    calls = []
    base_name = "ghcr.io/living-proof-labs/livingproof:17.4.0-development"

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=_inspect_payload(), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    gazebo_image.verify_image(
        "livingproof-gazebo:test",
        "17.4.0",
        AMD64_DEV,
        expected_base_name=base_name,
        runner=runner,
    )
    run_cmd = calls[1]
    assert "--network" in run_cmd and "none" in run_cmd
    probe = run_cmd[-1]
    assert "import gz.math7, gz.sim8" in probe
    assert "gz sim --versions" in probe
    assert "livingproof_verifier" in probe

    for payload in (
        _inspect_payload(arch="arm64"),
        _inspect_payload(user="root"),
        _inspect_payload(labels={}),
    ):
        with pytest.raises(ValueError):
            gazebo_image.verify_image(
                "livingproof-gazebo:test",
                "17.4.0",
                AMD64_DEV,
                expected_base_name=base_name,
                runner=lambda cmd, p=payload, **kw: subprocess.CompletedProcess(
                    cmd, 0, stdout=p, stderr=""
                ),
            )

    with pytest.raises(ValueError, match="Invalid expected version"):
        gazebo_image.verify_image("livingproof-gazebo:test", "latest", AMD64_DEV, runner=runner)
    with pytest.raises(ValueError, match="Invalid expected base digest"):
        gazebo_image.verify_image("livingproof-gazebo:test", "17.4.0", "bad", runner=runner)


def test_read_snapshot_validates_pin(tmp_path):
    assert gazebo_image.read_snapshot() == "20261216T000000Z"
    missing = tmp_path / "missing.pin"
    missing.write_text("UBUNTU_RELEASE=24.04\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing UBUNTU_SNAPSHOT"):
        gazebo_image.read_snapshot(missing)
    bad = tmp_path / "bad.pin"
    bad.write_text("UBUNTU_SNAPSHOT=latest\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid UBUNTU_SNAPSHOT"):
        gazebo_image.read_snapshot(bad)


def test_pinned_gazebo_inputs_match_recorded_provenance():
    expected = {
        "ubuntu-snapshot.pin": "47804b2f0ced3b43cb5c688f88088e12b89966afbf17b9bfdb7edc94efef9190",
        "ubuntu-packages.lock": "8e0fe9b68ed4207f038e3fa7c8d8d2b1f982ac732872ffd7e9f0a39c9228ff56",
        "gazebo.gpg": "15d0300460e0c9c0efb21fa9770c0bf228988a07d71c4fac985c2161954a25a4",
        "apt-install.sh": "ab6ba3298c761be6e7ad1b5619f7c7fe74eea7390833100c2f786acee016f65a",
        "install-gazebo-apt.sh": "e4801f177c0cdc1cdbb20b2bf6868255cb0735c42e3b8092e37bc63b16dd9525",
    }
    gazebo_dir = ROOT / "docker/gazebo"
    readme = (gazebo_dir / "README.md").read_text(encoding="utf-8")
    for name, digest in expected.items():
        actual = hashlib.sha256((gazebo_dir / name).read_bytes()).hexdigest()
        assert actual == digest, f"{name}: {actual} != {digest}"
        assert digest in readme


def test_gazebo_dockerfile_and_workflow_guards():
    dockerfile = (ROOT / "docker/gazebo/Dockerfile").read_text(encoding="utf-8")
    from_lines = [line.strip() for line in dockerfile.splitlines() if line.strip().startswith("FROM ")]
    assert from_lines == ["FROM ${DEVELOPMENT_IMAGE}"]
    assert "USER root" in dockerfile and dockerfile.rstrip().endswith("USER vscode")

    workflow_text = (ROOT / ".github/workflows/gazebo-image.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(workflow_text)
    assert ":latest" not in workflow_text
    assert workflow["permissions"] == {}
    # YAML 1.1 loads top-level `on:` as boolean True.
    triggers = workflow.get("on") or workflow[True]
    pr_paths = set(triggers["pull_request"]["paths"])
    assert {"tools/published_image.py", "tools/pypi_handoff.py"} <= pr_paths

    jobs = workflow["jobs"]
    resolve_step_ids = {step["id"] for step in jobs["resolve"]["steps"] if "id" in step}
    assert resolve_step_ids == {"resolve_pr", "resolve_run", "resolve_tag"}
    for key, expr in jobs["resolve"]["outputs"].items():
        referenced = set(re.findall(r"steps\.(\w+)\.outputs\." + re.escape(key), expr))
        assert referenced == resolve_step_ids, (key, expr)

    assert "needs.resolve.result == 'success'" in jobs["build-pr"]["if"]
    assert jobs["build-pr"].get("permissions", {}).get("packages") != "write"
    assert jobs["resolve"].get("permissions", {}).get("packages") != "write"

    publish = jobs["publish"]
    assert publish["permissions"]["packages"] == "write"
    assert "needs.resolve.outputs.version" in publish["concurrency"]["group"]
    checkout = publish["steps"][0]
    assert "ref" not in (checkout.get("with") or {})

    step_runs = [(s.get("name", ""), s.get("run", "")) for s in publish["steps"]]
    absent_checks = [i for i, (_, r) in enumerate(step_runs) if "check-absent" in r]
    push_index = next(i for i, (_, r) in enumerate(step_runs) if "docker push " in r)
    assert len(absent_checks) == 2
    assert absent_checks[0] < push_index and absent_checks[1] == push_index - 1
    for i in absent_checks:
        assert 'check-absent --image "$IMAGE_REPO:$VERSION-amd64"' in step_runs[i][1]
        assert 'check-absent --image "$IMAGE_REPO:$VERSION"' in step_runs[i][1]
