#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Runnable helpers for the reusable end-to-end system-test workflow."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

ACTION_DIR = Path(__file__).resolve().parent
REPO_ROOT = ACTION_DIR.parents[2]
if str(ACTION_DIR) not in sys.path:
    sys.path.insert(0, str(ACTION_DIR))

import check_sim_run  # noqa: E402
import check_system_run  # noqa: E402

# Callers that pass neither image-artifact nor image-ref pull this image (#313). It must be a
# published multi-arch release index; the verify workflow's default-image job resolves it on
# ghcr so a digest that does not exist fails CI instead of every downstream caller. Renovate
# updates the tag and digest together (customManagers in renovate.json).
DEFAULT_IMAGE_REF = (
    "ghcr.io/living-proof-labs/livingproof:15.0.1"
    "@sha256:9ca46cf0136c75bf80b7dbc9c8aaa99fbc851a3d8d63013bb8984b85335db8cc"
)
DEFAULT_IMAGE_PLATFORMS = ("linux/amd64", "linux/arm64")
IMAGE_REF_PATTERN = re.compile(
    r"ghcr\.io/(?P<repository>[a-z0-9._/-]+):(?P<tag>[0-9]+\.[0-9]+\.[0-9]+)"
    r"@(?P<digest>sha256:[0-9a-f]{64})"
)
INDEX_MEDIA_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
LOCAL_ARTIFACT_IMAGE = "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64"
PACKAGE_NAMES = (
    "livingproof",
    "livingproof-verifier",
    "livingproof-results",
    "livingproof-robot",
    "livingproof-sim",
    "livingproof-evaluator",
    "livingproof-reporter",
)


LIVINGPROOF = "/opt/livingproof/bin/livingproof"
SYNCED_ENV = "/tmp/synced-env"
BASE_PYTHON = "/opt/livingproof/bin/python"
# sync-candidate runs from this commit's package source, not the image's livingproof, so any
# image (one released before this command existed included) can take a candidate.
SYNC_SCRIPT = REPO_ROOT / "src" / "livingproof" / "system_test.py"
# main just before #376: its uv.lock pins livingproof-sim 5.0.0, below the 5.1.1 every image
# since then carries, so a candidate needing livingproof-sim>=5.1.1 must raise that floor.
RAISED_FLOOR_LOCK_REV = "db7e6417c8a344db13f5614963b84de774713840"
RAISED_FLOOR_REQUIREMENT = "livingproof-sim>=5.1.1"


class SystemTestError(Exception):
    """Raised when a system-test step fails validation."""


def _write_github_output(values: dict[str, str], output_path: str | None = None) -> None:
    target = output_path if output_path is not None else os.environ.get("GITHUB_OUTPUT", "")
    if not target:
        return
    with Path(target).open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def _verify_archive_checksum(dist_dir: Path, sums_name: str, archive_name: str) -> None:
    sums_path = dist_dir / sums_name
    if not sums_path.is_file():
        raise SystemTestError(f"Missing checksum file: {sums_path}")
    archive_path = dist_dir / archive_name
    if not archive_path.is_file():
        raise SystemTestError(f"Missing image archive: {archive_path}")

    expected: str | None = None
    for raw in sums_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+[* ]?(.+)", line)
        if match and Path(match.group(2)).name == archive_name:
            expected = match.group(1).lower()
            break
    if expected is None:
        raise SystemTestError(f"{archive_name} is not listed in {sums_path}")

    actual = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if actual != expected:
        raise SystemTestError(
            f"Checksum mismatch for {archive_name}: expected {expected}, got {actual}"
        )


def _registry_get(url: str, headers: dict[str, str], opener) -> tuple[dict[str, str], bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with opener(request, timeout=30) as response:
            return {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        raise SystemTestError(f"GET {url} returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise SystemTestError(f"GET {url} failed: {exc.reason}") from exc


def resolve_image_ref(
    image_ref: str = DEFAULT_IMAGE_REF,
    *,
    platforms: tuple[str, ...] = DEFAULT_IMAGE_PLATFORMS,
    opener=urllib.request.urlopen,
) -> str:
    """Confirm a ghcr tag@digest exists anonymously, matches its tag and is multi-arch."""
    match = IMAGE_REF_PATTERN.fullmatch(image_ref)
    if not match:
        raise SystemTestError(f"{image_ref} is not a ghcr.io/<repo>:<x.y.z>@sha256:<digest> ref")
    repository, tag, digest = match["repository"], match["tag"], match["digest"]
    _, token_body = _registry_get(
        f"https://ghcr.io/token?scope=repository:{repository}:pull", {}, opener
    )
    try:
        token = json.loads(token_body)["token"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SystemTestError("ghcr returned no anonymous pull token") from exc
    headers = {"Authorization": f"Bearer {token}", "Accept": ", ".join(INDEX_MEDIA_TYPES)}
    base = f"https://ghcr.io/v2/{repository}/manifests"
    by_digest_headers, body = _registry_get(f"{base}/{digest}", headers, opener)
    by_tag_headers, _ = _registry_get(f"{base}/{tag}", headers, opener)
    if by_digest_headers.get("docker-content-digest", digest) != digest:
        raise SystemTestError(f"ghcr served a different manifest for {digest}")
    tag_digest = by_tag_headers.get("docker-content-digest", "")
    if tag_digest != digest:
        raise SystemTestError(f"tag {tag} resolves to {tag_digest or 'nothing'}, not {digest}")
    try:
        index = json.loads(body)
        found = {
            f"{item['platform']['os']}/{item['platform']['architecture']}"
            for item in index["manifests"]
        }
    except (ValueError, KeyError, TypeError) as exc:
        raise SystemTestError(f"{image_ref} is not a multi-platform image index") from exc
    missing = [platform for platform in platforms if platform not in found]
    if missing:
        raise SystemTestError(f"{image_ref} lacks {', '.join(missing)}")
    print(f"{image_ref} resolves on ghcr with {', '.join(sorted(found))}")
    return digest


def load_image(
    *,
    image_artifact: str = "",
    image_ref: str = "",
    dist_dir: Path = Path("dist"),
    runner=subprocess.run,
) -> str:
    """Load an in-run image archive or pull a pinned runtime image."""
    if image_artifact:
        _verify_archive_checksum(dist_dir, "SHA256SUMS-amd64", "image-amd64.tar")
        runner(["docker", "load", "-i", str(dist_dir / "image-amd64.tar")], check=True)
        base = LOCAL_ARTIFACT_IMAGE
    else:
        base = image_ref or DEFAULT_IMAGE_REF
        runner(["docker", "pull", base], check=True)
    _write_github_output({"image": base})
    print(base)
    return base


def _in_image(image: str, args: list[str], failure: str, runner=subprocess.run) -> None:
    """Run a livingproof command in the image; the package decides, this reports its failure."""
    try:
        runner(
            ["docker", "run", "--rm", "--network", "none", "--entrypoint", LIVINGPROOF, image, *args],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise SystemTestError(failure) from exc


def _require_verifier(image: str, expected: str, runner=subprocess.run) -> None:
    if expected:
        _in_image(
            image,
            ["system-test", "require-verifier", "--expected", expected],
            f"Installed livingproof-verifier is not the {expected!r} the run asked for",
            runner,
        )


def _host_uv() -> str:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise SystemTestError("uv is required on the host to sync candidate dependencies")
    return uv_bin


def _sync_command(
    image: str, candidate_dir: Path, wheel_name: str, uv_bin: str, lock_dir: Path
) -> list[str]:
    """docker create/run arguments that sync a candidate wheel into SYNCED_ENV in image."""
    return [
        "-v", f"{candidate_dir.resolve()}:/mnt/candidate:ro",
        "-v", f"{uv_bin}:/tmp/uv:ro",
        "-v", f"{(lock_dir / 'pyproject.toml').resolve()}:/mnt/lock/pyproject.toml:ro",
        "-v", f"{(lock_dir / 'uv.lock').resolve()}:/mnt/lock/uv.lock:ro",
        "-v", f"{SYNC_SCRIPT.resolve()}:/mnt/sync/livingproof_sync.py:ro",
        "--entrypoint", BASE_PYTHON, image,
        "-I", "/mnt/sync/livingproof_sync.py", "sync-candidate",
        "--uv-bin", "/tmp/uv",
        "--lock-dir", "/mnt/lock",
        "--candidate-wheel", f"/mnt/candidate/{wheel_name}",
        "--target-env", SYNCED_ENV,
    ]


def _sync_record(stdout: str) -> dict:
    """Parse the sync record (the command's last stdout line) and print it to the job log.

    The record stays in the log, not run.json: the results schema has no field for it yet.
    """
    lines = stdout.strip().splitlines()
    try:
        record = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise SystemTestError("The candidate sync printed no record") from exc
    print("Candidate sync record:\n" + json.dumps(record, indent=2, sort_keys=True))
    return record


def write_floor_candidate(out_dir: Path, requirement: str, version: str = "999.0.0") -> Path:
    """Write a stand-in livingproof-verifier wheel whose only requirement is requirement.

    It replaces the Verifier in the image group, so syncing it must resolve requirement.
    """
    dist, name = "livingproof_verifier", "livingproof-verifier"
    info = f"{dist}-{version}.dist-info"
    files = {
        f"{info}/METADATA": (
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
            f"Requires-Dist: {requirement}\n"
        ).encode(),
        f"{info}/WHEEL": (
            b"Wheel-Version: 1.0\nGenerator: livingproof-system-test\n"
            b"Root-Is-Purelib: true\nTag: py3-none-any\n"
        ),
    }
    record = []
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    out_dir.mkdir(parents=True, exist_ok=True)
    wheel = out_dir / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return wheel


def raised_floor_check(
    *,
    image: str,
    lock_rev: str = RAISED_FLOOR_LOCK_REV,
    requirement: str = RAISED_FLOOR_REQUIREMENT,
    repo: Path = REPO_ROOT,
    work_dir: Path | None = None,
    runner=subprocess.run,
) -> dict:
    """Sync a candidate needing requirement against lock_rev's older lock in image.

    The image's sync-candidate command fails unless the lock did not satisfy requirement
    and the synced environment does, so this shows the sync raises a candidate's floor.
    """
    uv_bin = _host_uv()
    with tempfile.TemporaryDirectory() as tmp:
        work = work_dir or Path(tmp)
        lock_dir = work / "lock"
        lock_dir.mkdir(parents=True, exist_ok=True)
        try:
            for name in ("pyproject.toml", "uv.lock"):
                res = runner(["git", "-C", str(repo), "show", f"{lock_rev}:{name}"],
                             check=True, capture_output=True, text=True)
                (lock_dir / name).write_text(res.stdout, encoding="utf-8")
            wheel = write_floor_candidate(work / "candidate", requirement)
            result = runner(
                [
                    "docker", "run", "--rm",
                    *_sync_command(image, wheel.parent, wheel.name, uv_bin, lock_dir),
                    "--require-upgrade", requirement,
                ],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            raise SystemTestError(f"Raised-floor sync failed: {exc}") from exc
        return _sync_record(result.stdout)


def prepare_image(
    *,
    base_image: str,
    candidate_artifact: str = "",
    candidate_dir: Path = Path("candidate-dist"),
    lock_dir: Path = REPO_ROOT,
    mock: str = "pass",
    run_id: str = "local",
    run_attempt: str = "1",
    expected_verifier: str = "",
    runner=subprocess.run,
) -> dict[str, str]:
    """Sync a candidate wheel with uv.lock into a committed image or inspect base_image.

    A non-empty expected_verifier is the Verifier version the caller asked for; the image
    must report exactly that version.
    """
    if candidate_artifact:
        try:
            wheel_path, wheel_sha256, _ = check_system_run.check_candidate_checksums(
                candidate_dir
            )
        except check_system_run.SystemRunError as exc:
            raise SystemTestError(str(exc)) from exc
        uv_bin = _host_uv()
        wheel_name = wheel_path.name
        cname = f"candidate-install-{mock}-{run_id}-{run_attempt}"
        target_image = f"livingproof-system-test:{mock}-{run_id}-{run_attempt}"
        runner(["docker", "rm", "-f", cname], check=False, capture_output=True)
        try:
            runner(
                [
                    "docker", "create", "--name", cname,
                    *_sync_command(base_image, candidate_dir, wheel_name, uv_bin, lock_dir),
                ],
                check=True,
            )
            result = runner(["docker", "start", "-a", cname], check=True,
                            stdout=subprocess.PIPE, text=True)
            info = _sync_record(result.stdout)
            expected_ver = info["verifier"]
            lock_sha256 = info["lock_sha256"]
            if not expected_ver:
                raise SystemTestError("Expected one installed Verifier version from the candidate image")
            runner(
                [
                    "docker", "commit",
                    "--change", 'ENV PATH="/tmp/synced-env/bin:/usr/local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"',
                    "--change", 'ENTRYPOINT ["/tmp/synced-env/bin/livingproof"]',
                    "--change", 'CMD ["--help"]',
                    cname, target_image,
                ],
                check=True,
                capture_output=True,
            )
        finally:
            runner(["docker", "rm", "-f", cname], check=False, capture_output=True)
        outputs = {
            "image": target_image,
            "verifier-version": expected_ver,
            "wheel-name": wheel_name,
            "wheel-sha256": wheel_sha256,
            "lock-sha256": lock_sha256,
        }
    else:
        res = runner(
            [
                "docker", "run", "--rm",
                "--entrypoint", "/opt/livingproof/bin/python", base_image,
                "-c", 'import importlib.metadata as m; print(m.version("livingproof-verifier"))',
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        outputs = {
            "image": base_image,
            "verifier-version": res.stdout.strip(),
            "wheel-name": "",
            "wheel-sha256": "",
        }
    _require_verifier(outputs["image"], expected_verifier, runner)
    _write_github_output(outputs)
    print(json.dumps(outputs))
    return outputs


def check_image(*, image: str, mock: str, sim: str = "mock", runner=subprocess.run) -> str:
    """Verify the requested simulator's entry point and resolve the mock evaluator descriptor."""
    _in_image(
        image,
        ["system-test", "require-simulator", "--sim", sim],
        f"The image has no {sim} simulator entry point",
        runner,
    )
    res = runner(
        [
            "docker", "run", "--rm", "--entrypoint", "python", image, "-c",
            (
                "from livingproof_evaluator_mock import DESCRIPTORS_ROOT; "
                f'print(DESCRIPTORS_ROOT / "mock-evaluator-{mock}.json")'
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    descriptor = res.stdout.strip()
    _write_github_output({"path": descriptor})
    print(descriptor)
    return descriptor


def verify_verdict(
    *,
    verdict: str,
    expected: str,
    run_id: str,
    run_json: Path,
    mock: str,
    sim: str = "mock",
) -> None:
    """Validate recorded verdict, simulator provenance, and advisory payload."""
    if verdict != expected or not run_id or not run_json.is_file():
        raise SystemTestError(
            f"Expected verdict {expected}, a non-empty run_id, and an existing run_json file; "
            f"got verdict={verdict!r} run_id={run_id!r} run_json={str(run_json)!r}"
        )
    try:
        check_sim_run.check(run_json, sim)
    except check_sim_run.SimCheckError as exc:
        raise SystemTestError(str(exc)) from exc

    if mock == "advisory":
        run = json.loads(run_json.read_text(encoding="utf-8"))
        results = [
            item for item in run.get("artifacts") or []
            if isinstance(item, dict) and item.get("role") == "evaluator-result"
        ]
        if len(results) != 1:
            raise SystemTestError(
                f"advisory cell expected one evaluator result, found {len(results)}"
            )
        relative = results[0].get("path")
        if not isinstance(relative, str) or not relative:
            raise SystemTestError("advisory evaluator result has no path")
        payload = json.loads((run_json.parent / relative).read_text(encoding="utf-8"))
        advisory = payload.get("advisory") if isinstance(payload, dict) else None
        if not isinstance(advisory, dict) or not advisory:
            raise SystemTestError("advisory evaluator result has no advisory key")


def _inspect_image_summary(image: str, runner=subprocess.run) -> tuple[str, str]:
    if not image:
        return "", ""
    try:
        inspect = runner(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            check=False,
            capture_output=True,
            text=True,
        )
        image_id = inspect.stdout.strip() if inspect.returncode == 0 else ""
        pkg_code = (
            "import importlib.metadata as m\n"
            f"for name in {PACKAGE_NAMES!r}:\n"
            '    print(f"{name} {m.version(name)}")\n'
        )
        pkgs = runner(
            ["docker", "run", "--rm", "--entrypoint", "python", image, "-c", pkg_code],
            check=False,
            capture_output=True,
            text=True,
        )
        versions = ", ".join(pkgs.stdout.strip().splitlines()) if pkgs.returncode == 0 else ""
        return image_id, versions
    except OSError:
        return "", ""


def record_run(
    *,
    mock: str,
    label: str,
    prefix: str,
    candidate_artifact: str,
    run_id: str,
    verdict: str,
    expected_verifier: str,
    wheel_name: str,
    wheel_sha256: str,
    results_artifact: str,
    run_json: str,
    job_status: str,
    image: str,
    github_run_id: str,
    github_run_attempt: str,
    sim: str = "mock",
    runner=subprocess.run,
) -> dict[str, str]:
    """Record step outputs for the pass case and append the step summary."""
    outputs: dict[str, str] = {}
    if mock == "pass" and verdict and run_id:
        if not candidate_artifact:
            report_name = f"livingproof-report-{github_run_id}-{github_run_attempt}"
        else:
            report_name = f"{prefix}-report-{mock}-{github_run_id}-{github_run_attempt}"
        outputs = {
            "report-name": report_name,
            "verdict": verdict,
            "run-id": run_id,
            "verifier-version": expected_verifier,
        }
        _write_github_output(outputs)
    else:
        report_name = f"{prefix}-report-{mock}-{github_run_id}-{github_run_attempt}"

    image_id, versions = _inspect_image_summary(image, runner=runner)
    lines = [
        f"### {label} ({mock}: {job_status})",
        f"- Image: `{image or 'unset'}` ({image_id or 'unknown'})",
        f"- Verifier version: `{expected_verifier or 'unknown'}`",
    ]
    if wheel_name:
        lines.append(f"- Candidate wheel: `{wheel_name}` (sha256: `{wheel_sha256}`)")
    lines.extend([
        f"- Verdict: `{verdict or 'none'}`",
        f"- Run ID: `{run_id or 'none'}`",
        f"- Results artifact: `{results_artifact}`",
        f"- Report artifact: `{report_name}`",
    ])
    if versions:
        lines.append(f"- Image packages: `{versions}`")
    if run_json and Path(run_json).is_file():
        try:
            simulator = check_sim_run.check(Path(run_json), sim)
            lines.append(check_sim_run.summary_line(simulator))
        except check_sim_run.SimCheckError:
            pass

    summary_text = "\n".join(lines) + "\n"
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write(summary_text)
    else:
        print(summary_text, end="")
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_load = sub.add_parser("load-image")
    p_load.add_argument("--image-artifact", default=os.environ.get("IMAGE_ARTIFACT", ""))
    p_load.add_argument("--image-ref", default=os.environ.get("IMAGE_REF", ""))
    p_load.add_argument("--dist-dir", type=Path, default=Path("dist"))

    p_def = sub.add_parser("check-default-image")
    p_def.add_argument("--image-ref", default=DEFAULT_IMAGE_REF)

    p_prep = sub.add_parser("prepare-image")
    p_prep.add_argument("--base-image", default=os.environ.get("BASE_IMAGE", ""))
    p_prep.add_argument(
        "--candidate-artifact", default=os.environ.get("CANDIDATE_ARTIFACT", "")
    )
    p_prep.add_argument("--candidate-dir", type=Path, default=Path("candidate-dist"))
    p_prep.add_argument("--mock", default=os.environ.get("MOCK", "pass"))
    p_prep.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    p_prep.add_argument(
        "--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    )
    p_prep.add_argument(
        "--expected-verifier", default=os.environ.get("EXPECTED_VERIFIER", "")
    )

    p_floor = sub.add_parser("raised-floor-check")
    p_floor.add_argument("--image", default=os.environ.get("IMAGE") or LOCAL_ARTIFACT_IMAGE)
    p_floor.add_argument("--lock-rev", default=RAISED_FLOOR_LOCK_REV)
    p_floor.add_argument("--requirement", default=RAISED_FLOOR_REQUIREMENT)

    p_chk = sub.add_parser("check-image")
    p_chk.add_argument("--image", default=os.environ.get("IMAGE", ""))
    p_chk.add_argument("--mock", default=os.environ.get("MOCK", "pass"))
    p_chk.add_argument("--sim", default=os.environ.get("SIM") or "mock")

    p_ver = sub.add_parser("verify-verdict")
    p_ver.add_argument("--verdict", default=os.environ.get("VERDICT", ""))
    p_ver.add_argument("--expected", default=os.environ.get("EXPECTED", ""))
    p_ver.add_argument("--run-id", default=os.environ.get("RUN_ID", ""))
    p_ver.add_argument("--run-json", type=Path, default=Path(os.environ.get("RUN_JSON", "")))
    p_ver.add_argument("--mock", default=os.environ.get("MOCK", "pass"))
    p_ver.add_argument("--sim", default=os.environ.get("SIM") or "mock")

    p_rec = sub.add_parser("record")
    p_rec.add_argument("--mock", default=os.environ.get("MOCK", "pass"))
    p_rec.add_argument("--label", default=os.environ.get("LABEL", "System test"))
    p_rec.add_argument("--prefix", default=os.environ.get("PREFIX", "integration"))
    p_rec.add_argument(
        "--candidate-artifact", default=os.environ.get("CANDIDATE_ARTIFACT", "")
    )
    p_rec.add_argument("--run-id", default=os.environ.get("RUN_ID", ""))
    p_rec.add_argument("--verdict", default=os.environ.get("VERDICT", ""))
    p_rec.add_argument(
        "--expected-verifier", default=os.environ.get("EXPECTED_VERIFIER", "")
    )
    p_rec.add_argument("--wheel-name", default=os.environ.get("WHEEL_NAME", ""))
    p_rec.add_argument("--wheel-sha256", default=os.environ.get("WHEEL_SHA256", ""))
    p_rec.add_argument(
        "--results-artifact", default=os.environ.get("RESULTS_ARTIFACT", "")
    )
    p_rec.add_argument("--run-json", default=os.environ.get("RUN_JSON", ""))
    p_rec.add_argument("--job-status", default=os.environ.get("JOB_STATUS", "success"))
    p_rec.add_argument("--image", default=os.environ.get("IMAGE", ""))
    p_rec.add_argument(
        "--github-run-id", default=os.environ.get("GITHUB_RUN_ID", "local")
    )
    p_rec.add_argument(
        "--github-run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    )
    p_rec.add_argument("--sim", default=os.environ.get("SIM") or "mock")

    args = parser.parse_args(argv)
    try:
        if args.command == "load-image":
            load_image(
                image_artifact=args.image_artifact,
                image_ref=args.image_ref,
                dist_dir=args.dist_dir,
            )
        elif args.command == "check-default-image":
            resolve_image_ref(args.image_ref)
        elif args.command == "prepare-image":
            if not args.base_image:
                raise SystemTestError("--base-image is required")
            prepare_image(
                base_image=args.base_image,
                candidate_artifact=args.candidate_artifact,
                candidate_dir=args.candidate_dir,
                mock=args.mock,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                expected_verifier=args.expected_verifier,
            )
        elif args.command == "raised-floor-check":
            raised_floor_check(image=args.image, lock_rev=args.lock_rev,
                               requirement=args.requirement)
        elif args.command == "check-image":
            if not args.image:
                raise SystemTestError("--image is required")
            check_image(image=args.image, mock=args.mock, sim=args.sim)
        elif args.command == "verify-verdict":
            verify_verdict(
                verdict=args.verdict,
                expected=args.expected,
                run_id=args.run_id,
                run_json=args.run_json,
                mock=args.mock,
                sim=args.sim,
            )
        elif args.command == "record":
            record_run(
                mock=args.mock,
                label=args.label,
                prefix=args.prefix,
                candidate_artifact=args.candidate_artifact,
                run_id=args.run_id,
                verdict=args.verdict,
                expected_verifier=args.expected_verifier,
                wheel_name=args.wheel_name,
                wheel_sha256=args.wheel_sha256,
                results_artifact=args.results_artifact,
                run_json=args.run_json,
                job_status=args.job_status,
                image=args.image,
                github_run_id=args.github_run_id,
                github_run_attempt=args.github_run_attempt,
                sim=args.sim,
            )
    except SystemTestError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
