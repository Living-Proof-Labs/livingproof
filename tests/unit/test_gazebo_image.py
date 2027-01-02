# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the optional livingproof-gazebo image helper and workflow (#440, #441)."""

import json
from pathlib import Path
import re
import shutil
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
    for arch_tag in (
        arch_ref,
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0-arm64",
    ):
        gazebo_image.check_absent(
            arch_tag,
            runner=lambda *args, t=arch_tag, **kwargs: subprocess.CompletedProcess(
                args[0], 1, stdout="", stderr=f"ERROR: {t}: not found"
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
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:latest-arm64",
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0-s390x",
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
    assert f"EXPECTED_SNAPSHOT={gazebo_image.read_snapshot()}:amd64" in run_cmd
    assert "EXPECTED_ARCH=amd64" in run_cmd
    probe = run_cmd[-1]
    assert "import gz.math7, gz.sim8" in probe
    assert "gz sim --versions" in probe
    assert "livingproof_verifier" in probe
    assert "deb \\[arch=${EXPECTED_ARCH} " in probe

    arm64_calls = []

    def arm64_runner(cmd, **kwargs):
        arm64_calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=_inspect_payload(arch="arm64"), stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    gazebo_image.verify_image(
        "livingproof-gazebo:test-arm64",
        "17.4.0",
        AMD64_DEV,
        expected_base_name=base_name,
        expected_arch="arm64",
        runner=arm64_runner,
    )
    assert f"EXPECTED_SNAPSHOT={gazebo_image.read_snapshot()}:arm64" in arm64_calls[1]
    assert "EXPECTED_ARCH=arm64" in arm64_calls[1]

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

    with pytest.raises(ValueError, match="Expected arm64"):
        gazebo_image.verify_image(
            "livingproof-gazebo:test",
            "17.4.0",
            AMD64_DEV,
            expected_base_name=base_name,
            expected_arch="arm64",
            runner=runner,
        )
    with pytest.raises(ValueError, match="Unsupported architecture"):
        gazebo_image.verify_image(
            "livingproof-gazebo:test",
            "17.4.0",
            AMD64_DEV,
            expected_arch="s390x",
            runner=runner,
        )
    with pytest.raises(ValueError, match="Invalid expected version"):
        gazebo_image.verify_image("livingproof-gazebo:test", "latest", AMD64_DEV, runner=runner)
    with pytest.raises(ValueError, match="Invalid expected base digest"):
        gazebo_image.verify_image("livingproof-gazebo:test", "17.4.0", "bad", runner=runner)


def test_verify_manifest_requires_distinct_amd64_and_arm64_descriptors():
    ref = f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0"
    digest_ref = f"{gazebo_image.GAZEBO_IMAGE_NAME}@{AMD64_DEV}"
    amd = "sha256:" + "4" * 64
    arm = "sha256:" + "5" * 64

    def manifest(media="application/vnd.oci.image.index.v1+json", entries=None):
        return json.dumps(
            {
                "mediaType": media,
                "manifests": entries
                if entries is not None
                else [
                    {"digest": amd, "platform": {"os": "linux", "architecture": "amd64"}},
                    {"digest": arm, "platform": {"os": "linux", "architecture": "arm64"}},
                    {"digest": "sha256:" + "6" * 64, "platform": {"os": "unknown", "architecture": "unknown"}},
                ],
            }
        )

    for candidate in (ref, digest_ref):
        found = gazebo_image.verify_manifest(
            candidate,
            runner=lambda cmd, **kw: subprocess.CompletedProcess(
                cmd, 0, stdout=manifest(), stderr=""
            ),
        )
        assert found == {"amd64": amd, "arm64": arm}

    assert gazebo_image.verify_manifest(
        ref,
        runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd,
            0,
            stdout=manifest(media="application/vnd.docker.distribution.manifest.list.v2+json"),
            stderr="",
        ),
    ) == {"amd64": amd, "arm64": arm}

    bad_payloads = [
        "[]",
        json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": {}}),
        json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": ["bad"]}),
        manifest(media="application/vnd.oci.image.manifest.v1+json"),
        manifest(entries=[{"digest": amd, "platform": {"os": "linux", "architecture": "amd64"}}]),
        manifest(
            entries=[
                {"digest": amd, "platform": {"os": "linux", "architecture": "amd64"}},
                {"digest": amd, "platform": {"os": "linux", "architecture": "arm64"}},
            ]
        ),
        manifest(
            entries=[
                {"digest": amd, "platform": {"os": "linux", "architecture": "amd64"}},
                {"digest": arm, "platform": {"os": "linux", "architecture": "amd64"}},
            ]
        ),
        manifest(
            entries=[
                {"digest": "bad", "platform": {"os": "linux", "architecture": "amd64"}},
                {"digest": arm, "platform": {"os": "linux", "architecture": "arm64"}},
            ]
        ),
    ]
    for payload in bad_payloads:
        with pytest.raises(ValueError):
            gazebo_image.verify_manifest(
                ref,
                runner=lambda cmd, p=payload, **kw: subprocess.CompletedProcess(
                    cmd, 0, stdout=p, stderr=""
                ),
            )
    for bad_ref in (
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:latest",
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0-amd64",
        f"{gazebo_image.GAZEBO_IMAGE_NAME}:17.4.0-arm64",
    ):
        with pytest.raises(ValueError, match="unexpected manifest reference"):
            gazebo_image.verify_manifest(bad_ref)


def test_read_snapshot_validates_pin(tmp_path):
    pin = (ROOT / "docker/gazebo/ubuntu-snapshot.pin").read_text(encoding="utf-8")
    recorded = re.search(r"^UBUNTU_SNAPSHOT=(\S+)$", pin, re.M).group(1)
    assert gazebo_image.read_snapshot() == recorded
    missing = tmp_path / "missing.pin"
    missing.write_text("UBUNTU_RELEASE=24.04\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing UBUNTU_SNAPSHOT"):
        gazebo_image.read_snapshot(missing)
    bad = tmp_path / "bad.pin"
    bad.write_text("UBUNTU_SNAPSHOT=latest\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid UBUNTU_SNAPSHOT"):
        gazebo_image.read_snapshot(bad)


def test_gazebo_locks_record_the_pinned_snapshot():
    snapshot = gazebo_image.read_snapshot()
    for name in ("ubuntu-packages.lock", "ubuntu-packages-arm64.lock"):
        header = (ROOT / "docker/gazebo" / name).read_text(encoding="utf-8")
        recorded = re.search(r"^# Ubuntu snapshot: (\S+)$", header, re.M)
        assert recorded is not None, name
        assert recorded.group(1) == snapshot, name


@pytest.mark.parametrize("lock_name", ["ubuntu-packages.lock", "ubuntu-packages-arm64.lock"])
def test_gazebo_locks_do_not_require_downgrades_from_development_image(lock_name):
    # Packages already present in the 17.9.23 development image that the
    # previous Gazebo snapshot could no longer satisfy (#545). Newer compatible
    # versions remain allowed; this is a compatibility floor, not an exact pin.
    if shutil.which("dpkg") is None:
        pytest.skip("dpkg is required to compare Debian package versions")
    minimums = {
        "krb5-multidev": "1.20.1-6ubuntu2.13",
        "libgssrpc4t64": "1.20.1-6ubuntu2.13",
        "libkadm5clnt-mit12": "1.20.1-6ubuntu2.13",
        "libkadm5srv-mit12": "1.20.1-6ubuntu2.13",
        "libkdb5-10t64": "1.20.1-6ubuntu2.13",
        "libkrb5-dev": "1.20.1-6ubuntu2.13",
        "libheif1": "1.17.6-1ubuntu4.12",
        "libheif-dev": "1.17.6-1ubuntu4.12",
        "libheif-plugin-aomdec": "1.17.6-1ubuntu4.12",
    }
    text = (ROOT / "docker/gazebo" / lock_name).read_text(encoding="utf-8")
    locked = dict(
        line.split("=", 1)
        for line in text.splitlines()
        if line and not line.startswith("#") and " sha256:" not in line
    )
    for package, minimum in minimums.items():
        assert package in locked, (lock_name, package)
        result = subprocess.run(
            ["dpkg", "--compare-versions", locked[package], "ge", minimum],
            check=False,
        )
        assert result.returncode == 0, (
            f"{lock_name}: {package} {locked[package]} is older than "
            f"the development image requires ({minimum}); refresh the Gazebo apt snapshot"
        )
    kerberos_versions = {
        locked[name]
        for name in minimums
        if any(part in name for part in ("krb5", "kadm5", "kdb5", "gssrpc"))
    }
    assert len(kerberos_versions) == 1, (lock_name, kerberos_versions)


def test_gazebo_dockerfile_and_workflow_guards():
    dockerfile = (ROOT / "docker/gazebo/Dockerfile").read_text(encoding="utf-8")
    from_lines = [line.strip() for line in dockerfile.splitlines() if line.strip().startswith("FROM ")]
    assert from_lines == ["FROM ${DEVELOPMENT_IMAGE}"]
    assert "USER root" in dockerfile and dockerfile.rstrip().endswith("USER vscode")
    assert "linux/amd64 and linux/arm64" in dockerfile
    assert "only; see #441" not in dockerfile

    workflow_text = (ROOT / ".github/workflows/gazebo-image.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(workflow_text)
    assert ":latest" not in workflow_text
    assert "only; see #441" not in workflow_text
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

    expected_matrix = [
        {"arch": "amd64", "platform": "linux/amd64", "runner": "ubuntu-24.04"},
        {"arch": "arm64", "platform": "linux/arm64", "runner": "ubuntu-24.04-arm"},
    ]
    assert "needs.resolve.result == 'success'" in jobs["build-pr"]["if"]
    assert jobs["build-pr"]["strategy"]["matrix"]["include"] == expected_matrix
    assert jobs["build-pr"].get("permissions", {}).get("packages") != "write"
    assert jobs["resolve"].get("permissions", {}).get("packages") != "write"
    assert '--arch "$ARCH"' in "\n".join(s.get("run", "") for s in jobs["build-pr"]["steps"])

    publish_arch = jobs["publish-arch"]
    assert "github.ref == 'refs/heads/main' && github.ref_protected" in publish_arch["if"]
    assert publish_arch["permissions"]["packages"] == "write"
    assert publish_arch["strategy"]["matrix"]["include"] == expected_matrix
    assert "needs.resolve.outputs.version" in publish_arch["concurrency"]["group"]
    assert "matrix.arch" in publish_arch["concurrency"]["group"]
    checkout = publish_arch["steps"][0]
    assert "ref" not in (checkout.get("with") or {})

    step_runs = [(s.get("name", ""), s.get("run", "")) for s in publish_arch["steps"]]
    absent_checks = [i for i, (_, r) in enumerate(step_runs) if "check-absent" in r]
    push_index = next(i for i, (_, r) in enumerate(step_runs) if "docker push " in r)
    assert len(absent_checks) == 2
    assert absent_checks[0] < push_index and absent_checks[1] == push_index - 1
    for i in absent_checks:
        assert 'check-absent --image "$IMAGE_REPO:$VERSION-$ARCH"' in step_runs[i][1]
        assert 'check-absent --image "$IMAGE_REPO:$VERSION"' in step_runs[i][1]
    verify_runs = [r for _, r in step_runs if "tools.gazebo_image verify " in r]
    assert len(verify_runs) == 2 and all('--arch "$ARCH"' in r for r in verify_runs)

    manifest = jobs["manifest"]
    assert manifest["needs"] == ["resolve", "publish-arch"]
    assert "needs.publish-arch.result == 'success'" in manifest["if"]
    assert "github.ref == 'refs/heads/main' && github.ref_protected" in manifest["if"]
    assert manifest["permissions"]["packages"] == "write"
    assert "needs.resolve.outputs.version" in manifest["concurrency"]["group"]
    manifest_runs = "\n".join(s.get("run", "") for s in manifest["steps"])
    assert manifest_runs.index('check-absent --image "$IMAGE_REPO:$VERSION"') < manifest_runs.index(
        "imagetools create"
    )
    assert '"$IMAGE_REPO:$VERSION-amd64"' in manifest_runs
    assert '"$IMAGE_REPO:$VERSION-arm64"' in manifest_runs
    assert 'verify-manifest --image "$IMAGE_REPO:$VERSION"' in manifest_runs
    logout_i = next(i for i, s in enumerate(manifest["steps"]) if s.get("name") == "Log out of GHCR")
    anon_i = next(
        i for i, s in enumerate(manifest["steps"]) if s.get("name") == "Check anonymous pull availability"
    )
    assert manifest["steps"][logout_i].get("if") == "always()"
    assert logout_i < anon_i


def test_gazebo_apt_deadline_fits_within_workflow_timeout():
    dockerfile = (ROOT / "docker/gazebo/Dockerfile").read_text(encoding="utf-8")
    dockerfile_match = re.search(r"^ARG LPL_APT_DEADLINE=(\d+)$", dockerfile, re.M)
    assert dockerfile_match is not None
    deadline = int(dockerfile_match.group(1))
    assert deadline >= 2400
    assert 'LPL_APT_DEADLINE="${LPL_APT_DEADLINE}"' in dockerfile
    assert 'LPL_APT_INSTALL_TIMEOUT="${LPL_APT_DEADLINE}"' in dockerfile

    script = (ROOT / "docker/gazebo/install-gazebo-apt.sh").read_text(encoding="utf-8")
    script_deadline = re.search(r"LPL_APT_DEADLINE=\$\{LPL_APT_DEADLINE:-(\d+)\}", script)
    script_install = re.search(
        r"LPL_APT_INSTALL_TIMEOUT=\$\{LPL_APT_INSTALL_TIMEOUT:-(\d+)\}", script
    )
    assert script_deadline is not None and int(script_deadline.group(1)) == deadline
    assert script_install is not None and int(script_install.group(1)) == deadline

    workflow = yaml.safe_load((ROOT / ".github/workflows/gazebo-image.yml").read_text(encoding="utf-8"))
    for job_name in ("build-pr", "publish-arch"):
        timeout_seconds = workflow["jobs"][job_name]["timeout-minutes"] * 60
        assert timeout_seconds - deadline >= 900, (job_name, timeout_seconds, deadline)


def test_adapter_requirements_use_locked_wheel(tmp_path):
    lock = tmp_path / "uv.lock"
    url = "https://files.pythonhosted.org/packages/example/livingproof_sim_gazebo-2.11.0-py3-none-any.whl"
    digest = "sha256:" + "a" * 64
    content = (
        '[[package]]\nname = "livingproof-sim-gazebo"\nversion = "2.11.0"\n'
        f'wheels = [{{ url = "{url}", hash = "{digest}" }}]\n'
    )
    lock.write_text(content, encoding="utf-8")
    assert gazebo_image.adapter_requirements(lock) == f"livingproof-sim-gazebo==2.11.0 --hash={digest}\n"

    lock.write_text(content.replace(digest, "sha256:bad"), encoding="utf-8")
    with pytest.raises(ValueError, match="wheel hash"):
        gazebo_image.adapter_requirements(lock)
    lock.write_text(content.replace("https://files.pythonhosted.org/", "https://example.com/"), encoding="utf-8")
    with pytest.raises(ValueError, match="wheel URL"):
        gazebo_image.adapter_requirements(lock)
    lock.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        gazebo_image.adapter_requirements(lock)


def test_gazebo_probe_loads_simulator_despite_unrelated_system_metadata(tmp_path):
    calls = []

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=_inspect_payload(), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    gazebo_image.verify_image("livingproof-gazebo:test", "17.4.0", AMD64_DEV, runner=runner)
    probe = calls[1][-1]
    start = probe.index('print("livingproof", v)')
    start = probe.index("\n", start) + 1
    end = probe.index("livingproof --help")
    selected = "set -euo pipefail\n" + probe[start:end]

    modules = tmp_path / "modules"
    (modules / "google").mkdir(parents=True)
    (modules / "gz").mkdir()
    (modules / "livingproof_sim_gazebo-2.11.0.dist-info").mkdir()
    (modules / "livingproof_sim_gazebo-2.11.0.dist-info" / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: livingproof-sim-gazebo\nVersion: 2.11.0\n"
    )
    files = {
        "google/__init__.py": "",
        "google/protobuf.py": "__version__ = '5.29.0'\n",
        "gz/__init__.py": "",
        "gz/math7.py": "",
        "gz/sim8.py": "",
        "livingproof_sim.py": (
            "class ControlledSimulator:\n    pass\n"
            "class GazeboSimulator(ControlledSimulator):\n    pass\n"
            "def load_sim(name):\n    assert name == 'gazebo'\n    return GazeboSimulator()\n"
        ),
        "pip/__init__.py": "",
        "pip/__main__.py": (
            "raise SystemExit('colcon-core 0.21.3 has requirement setuptools<80,>=30.3.0')\n"
        ),
    }
    for name, content in files.items():
        target = modules / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    python = tmp_path / "python"
    python.write_text('#!/bin/sh\nexec "' + sys.executable + '" "$@"\n')
    python.chmod(0o755)
    selected = selected.replace("/opt/livingproof/bin/python", str(python))

    def run():
        return subprocess.run(
            ["bash", "-c", selected],
            env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(modules), "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
        )

    result = run()
    assert result.returncode == 0, result.stderr
    assert "livingproof-sim-gazebo 2.11.0" in result.stdout

    (modules / "gz" / "sim8.py").unlink()
    result = run()
    assert result.returncode != 0


def test_gazebo_adapter_install_records_image_package(tmp_path):
    import hashlib
    import importlib.metadata
    import importlib.util
    import zipfile

    wheels = tmp_path / "wheels"
    wheels.mkdir()
    info = "livingproof_sim_gazebo-9.8.7.dist-info"
    wheel = wheels / "livingproof_sim_gazebo-9.8.7-py3-none-any.whl"
    contents = {
        "gazebo_adapter_probe.py": "VALUE = 1\n",
        info + "/METADATA": "Metadata-Version: 2.1\nName: livingproof-sim-gazebo\nVersion: 9.8.7\n",
        info + "/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(name + ",,\n" for name in contents) + info + "/RECORD,,\n"
    contents[info + "/RECORD"] = record
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, content in contents.items():
            archive.writestr(name, content)

    lock = tmp_path / "uv.lock"
    digest = "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest()

    # Unit tests run in the development virtualenv, which may not contain pip.
    pip_python = sys.executable
    if importlib.util.find_spec("pip") is None:
        pip_python = "/opt/livingproof/bin/python"
    assert Path(pip_python).is_file(), "A Python interpreter with pip is required"

    def install(target, wheel_digest):
        lock.write_text(
            '[[package]]\nname = "livingproof-sim-gazebo"\nversion = "9.8.7"\n'
            f'wheels = [{{ url = "https://files.pythonhosted.org/packages/example/{wheel.name}", '
            f'hash = "{wheel_digest}" }}]\n'
        )
        requirements = tmp_path / "requirements.txt"
        requirements.write_text(gazebo_image.adapter_requirements(lock))
        # Serve the same local wheel for either installation method, without network access.
        guard = tmp_path / "guard"
        guard.mkdir(exist_ok=True)
        (guard / "sitecustomize.py").write_text(
            "import io, socket\n"
            "from pathlib import Path\n"
            "import pip._vendor.requests as requests\n"
            "from pip._vendor.urllib3.response import HTTPResponse\n"
            "def offline(*args, **kwargs):\n"
            "    raise OSError('network disabled in test')\n"
            "socket.socket.connect = offline\n"
            "socket.create_connection = offline\n"
            "def send(self, request, **kwargs):\n"
            "    if not request.url.startswith('https://files.pythonhosted.org/'):\n"
            "        raise OSError('unexpected URL: ' + request.url)\n"
            f"    data = Path({str(wheel)!r}).read_bytes()\n"
            "    response = requests.Response()\n"
            "    response.status_code = 200\n"
            "    response._content = data\n"
            "    response.headers['Content-Length'] = str(len(data))\n"
            "    response.url = request.url\n"
            "    response.request = request\n"
            "    response.raw = HTTPResponse(body=io.BytesIO(data), headers=response.headers, preload_content=False)\n"
            "    return response\n"
            "requests.Session.send = send\n"
        )
        return subprocess.run(
            [
                pip_python, "-m", "pip", "install", "--disable-pip-version-check",
                "--no-cache-dir", "--no-deps", "--only-binary=:all:", "--require-hashes",
                "--no-index", "--find-links", str(wheels), "--target", str(target),
                "-r", str(requirements), "--retries", "0",
            ],
            env={
                "PATH": "/usr/bin:/bin",
                "PYTHONPATH": str(guard),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PIP_CONFIG_FILE": "/dev/null",
            },
            capture_output=True,
            text=True,
        )

    target = tmp_path / "installed"
    result = install(target, digest)
    assert result.returncode == 0, result.stdout + result.stderr
    dist = next(d for d in importlib.metadata.distributions(path=[str(target)])
                if d.metadata["Name"] == "livingproof-sim-gazebo")
    assert dist.version == "9.8.7"
    assert dist.read_text("direct_url.json") is None

    bad = install(tmp_path / "bad", "sha256:" + "0" * 64)
    assert bad.returncode != 0
    assert "DO NOT MATCH THE HASHES" in bad.stderr

    probe = []

    def runner(cmd, **kwargs):
        probe.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 0,
            stdout=_inspect_payload() if cmd[:3] == ["docker", "image", "inspect"] else "",
            stderr="",
        )

    gazebo_image.verify_image("livingproof-gazebo:test", "17.4.0", AMD64_DEV, runner=runner)
    checks = [line for line in probe[1][-1].splitlines() if "direct_url.json" in line]
    assert len(checks) == 1
    code = "import importlib.metadata, sys\n" \
           "m = type('M', (), {'distribution': staticmethod(lambda name: next(iter(importlib.metadata.distributions(path=[sys.argv[1]]))))})\n" \
           + checks[0]
    def check():
        return subprocess.run([sys.executable, "-c", code, str(target)], capture_output=True, text=True)
    assert check().returncode == 0
    (target / info / "direct_url.json").write_text('{"url":"file:///tmp/override.whl"}')
    assert check().returncode != 0
