# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the optional livingproof-gazebo image helper and workflow (#440)."""

import hashlib
import json
from pathlib import Path
import subprocess

import pytest
import yaml

from tools import gazebo_image

ROOT = Path(__file__).resolve().parents[2]
AMD64_DEV = "sha256:" + "1" * 64
ROOT_DIGEST = "sha256:" + "2" * 64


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


def test_development_image_extracts_agreeing_development_digest_not_root():
    image, digest = gazebo_image.development_image(_release_body())
    assert digest == AMD64_DEV
    assert image == f"ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}"


def test_development_image_refuses_disagreeing_or_missing_digests():
    other = "sha256:" + "3" * 64
    with pytest.raises(ValueError, match="disagree"):
        gazebo_image.development_image(_release_body(dev_amd64=AMD64_DEV, dev_arm64=other))
    with pytest.raises(ValueError, match="both development manifest digests"):
        gazebo_image.development_image("### root\n")


def test_resolve_release_tag_and_latest_refuse_draft_and_prerelease():
    valid = {"tag_name": "v17.3.4", "draft": False, "prerelease": False, "body": _release_body()}
    assert gazebo_image.resolve_release_tag("v17.3.4", request=lambda p: valid) == {
        "image": f"ghcr.io/living-proof-labs/livingproof@{AMD64_DEV}",
        "base_name": "ghcr.io/living-proof-labs/livingproof:17.3.4-development",
        "base_digest": AMD64_DEV,
        "version": "17.3.4",
        "release_tag": "v17.3.4",
    }
    assert gazebo_image.resolve_latest(request=lambda p: valid)["version"] == "17.3.4"
    for bad in ({**valid, "draft": True}, {**valid, "prerelease": True}):
        with pytest.raises(ValueError):
            gazebo_image.resolve_release_tag("v17.3.4", request=lambda p, b=bad: b)
        with pytest.raises(ValueError):
            gazebo_image.resolve_latest(request=lambda p, b=bad: b)


def test_check_absent_enforces_immutability_and_fails_closed():
    ref = f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0"

    def exists(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout="Manifest: ok", stderr="")

    with pytest.raises(ValueError, match="already exists"):
        gazebo_image.check_absent(ref, runner=exists)

    def missing(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 1, stdout="", stderr="ERROR: not found")

    gazebo_image.check_absent(ref, runner=missing)

    def auth_error(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 1, stdout="", stderr="ERROR: 401 unauthorized")

    with pytest.raises(ValueError, match="Could not confirm tag absence"):
        gazebo_image.check_absent(ref, runner=auth_error)

    with pytest.raises(ValueError, match="moving"):
        gazebo_image.check_absent(f"{gazebo_image.GAZEBO_IMAGE_NAME}:latest", runner=missing)


def test_verify_image_checks_metadata_and_runs_offline_probe():
    calls = []
    inspect_payload = json.dumps(
        [
            {
                "Architecture": "amd64",
                "Config": {
                    "User": "vscode",
                    "Labels": {
                        "org.opencontainers.image.title": "livingproof-gazebo",
                        "org.opencontainers.image.version": "17.4.0",
                        "org.opencontainers.image.base.digest": AMD64_DEV,
                    },
                },
            }
        ]
    )

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=inspect_payload, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    gazebo_image.verify_image("livingproof-gazebo:test", "17.4.0", AMD64_DEV, runner=runner)
    run_cmd = calls[1]
    assert "--network" in run_cmd and "none" in run_cmd
    probe = run_cmd[-1]
    assert "import gz.math7, gz.sim8" in probe
    assert "gz sim --versions" in probe
    assert "livingproof_verifier" in probe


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
    assert gazebo_image.read_snapshot() == "20261216T000000Z"


def test_gazebo_dockerfile_and_workflow_keep_root_and_development_unchanged():
    dockerfile = (ROOT / "docker/gazebo/Dockerfile").read_text(encoding="utf-8")
    from_lines = [line.strip() for line in dockerfile.splitlines() if line.strip().startswith("FROM ")]
    assert from_lines == ["FROM ${DEVELOPMENT_IMAGE}"]
    assert "USER root" in dockerfile and dockerfile.rstrip().endswith("USER vscode")

    workflow = yaml.safe_load((ROOT / ".github/workflows/gazebo-image.yml").read_text(encoding="utf-8"))
    assert workflow["permissions"] == {}
    jobs = workflow["jobs"]
    assert jobs["build-pr"].get("permissions", {}).get("packages") != "write"
    assert jobs["resolve"].get("permissions", {}).get("packages") != "write"
    assert jobs["publish"]["permissions"]["packages"] == "write"
    assert "check-absent" in json.dumps(jobs["publish"]["steps"])
    assert ":latest" not in (ROOT / ".github/workflows/gazebo-image.yml").read_text(encoding="utf-8")
