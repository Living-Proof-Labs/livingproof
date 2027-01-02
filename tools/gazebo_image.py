# SPDX-License-Identifier: Apache-2.0
"""Resolve, check, and verify the optional livingproof-gazebo image (#440, #441).

The image layers locked Gazebo Harmonic apt packages from ``docker/gazebo/``
on top of a digest-pinned released ``livingproof:<version>-development`` image.
There is no ``latest`` fallback and existing immutable version tags are never
overwritten.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

from tools.published_image import (
    CONSUMPTION,
    IMAGE_NAME,
    PUBLIC_ASSETS,
    PULL,
    RELEASE_NAMES,
    VERSION,
    attempt_of,
    one_job,
    succeeded,
)
from tools.pypi_handoff import (
    REPO,
    RUN,
    SHA,
    VERIFY,
    api,
    git,
    require,
    resolve_tag,
    trusted_run,
)

ROOT = Path(__file__).resolve().parents[1]
GAZEBO_DIR = ROOT / "docker/gazebo"
GAZEBO_IMAGE_NAME = "ghcr.io/living-proof-labs/livingproof-gazebo"
SUPPORTED_ARCHES = ("amd64", "arm64")
RELEASE_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
GAZEBO_TAG_REF = re.compile(
    rf"{re.escape(GAZEBO_IMAGE_NAME)}:(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:{'|'.join(SUPPORTED_ARCHES)}))?"
)
GAZEBO_INDEX_REF = re.compile(
    rf"{re.escape(GAZEBO_IMAGE_NAME)}(?::(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)|@sha256:[0-9a-f]{{64}})"
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ABSENT_MARKERS = (
    "manifest unknown",
    "name unknown",
    "no such manifest",
    "manifest not found",
    "repository does not exist",
    "404 not found",
)


def development_image(body):
    """Return ``(digest_ref, digest)`` for the release's agreeing development manifest."""
    require(isinstance(body, str) and body.strip(), "Release notes are missing")
    section = None
    found = {}
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            section = None
            continue
        if line.startswith("### "):
            section = line[4:].strip()
            continue
        if section != "development":
            continue
        match = PULL.fullmatch(line)
        if line.startswith("docker pull "):
            require(match is not None, "Development image pull is not pinned by manifest digest")
            platform, digest = match.group(1), match.group("digest")
            previous = found.get(platform)
            require(previous in {None, digest}, "Development manifest digests disagree")
            found[platform] = digest
    require(
        set(found) == {"amd64", "arm64"},
        "Release notes do not name both development manifest digests",
    )
    digests = set(found.values())
    require(len(digests) == 1, "Development manifest digests disagree")
    digest = digests.pop()
    return f"{IMAGE_NAME}@{digest}", digest


def _build_outputs(record, tag):
    require(RELEASE_TAG.fullmatch(tag) is not None, f"Invalid release tag: {tag}")
    version = tag[1:]
    require(record.get("tag_name") == tag, "Release tag does not match requested release")
    require(record.get("draft") is False, "Refusing a draft release")
    require(record.get("prerelease") is False, "Refusing a prerelease")
    image, digest = development_image(record.get("body") or "")
    return {
        "image": image,
        "base_name": f"{IMAGE_NAME}:{version}-development",
        "base_digest": digest,
        "version": version,
        "release_tag": tag,
    }


def _record_outputs(tag, request=api):
    require(RELEASE_TAG.fullmatch(tag) is not None, f"Invalid release tag: {tag}")
    record = request(f"releases/tags/{tag}")
    return _build_outputs(record, tag)


def resolve_run(run_id, attempt, sha, repo_id, request=api, command=git):
    """Resolve the released development image from one successful verify.yml run."""
    require(
        RUN.fullmatch(run_id) and RUN.fullmatch(attempt) and SHA.fullmatch(sha),
        "Invalid release run, attempt or source",
    )
    path = f"actions/runs/{run_id}/attempts/{attempt}"
    run = request(path)
    trusted_run(run, run_id, repo_id, VERIFY, "push")
    require(
        str(run.get("run_attempt")) == attempt
        and run.get("head_sha") == sha
        and run.get("status") == "completed"
        and run.get("conclusion") == "success",
        "The exact verification attempt must have succeeded at the release source",
    )
    evidence = request(f"{path}/jobs?per_page=100")
    jobs = evidence["jobs"]
    require(evidence.get("total_count") == len(jobs), "Incomplete workflow job response")
    release = one_job(jobs, RELEASE_NAMES, "release")
    conclusion = attempt_of(release, run_id, attempt, sha, "Release")
    if conclusion == "skipped":
        return {}
    require(conclusion == "success", "Release job did not succeed")
    publish = one_job(jobs, "publish", "publish")
    conclusion = attempt_of(publish, run_id, attempt, sha, "Publish")
    if conclusion == "skipped":
        return {}
    require(conclusion == "success", "GitHub publish did not succeed")
    assets = [step for step in publish.get("steps") or [] if step.get("name") == PUBLIC_ASSETS]
    require(
        len(assets) == 1
        and assets[0].get("status") == "completed"
        and assets[0].get("conclusion") == "success",
        "The exact GitHub publish job did not verify public release assets",
    )
    succeeded(jobs, "manifest", run_id, attempt, sha)
    for name in sorted(CONSUMPTION):
        succeeded(jobs, name, run_id, attempt, sha)
    tag = resolve_tag(sha, command)
    return _record_outputs(tag, request=request)


def resolve_release_tag(tag, request=api):
    """Resolve the development image for one published stable release tag."""
    return _record_outputs(tag, request=request)


def resolve_latest(request=api):
    """Resolve the development image for the latest published stable release."""
    record = request("releases/latest")
    tag = record.get("tag_name") or ""
    return _build_outputs(record, tag)


def read_snapshot(pin_path=GAZEBO_DIR / "ubuntu-snapshot.pin"):
    """Read ``UBUNTU_SNAPSHOT`` from the pinned snapshot file."""
    for line in Path(pin_path).read_text(encoding="utf-8").splitlines():
        if line.startswith("UBUNTU_SNAPSHOT="):
            value = line.split("=", 1)[1].strip()
            require(
                bool(re.fullmatch(r"20[0-9]{6}T[0-9]{6}Z", value)),
                f"Invalid UBUNTU_SNAPSHOT: {value!r}",
            )
            return value
    raise ValueError(f"Missing UBUNTU_SNAPSHOT in {pin_path}")


def is_absent_error(output, image_ref, returncode):
    if returncode == 127:
        return False
    lowered = output.lower()
    if any(marker in lowered for marker in ABSENT_MARKERS):
        return True
    ref_lower = image_ref.lower()
    return any(
        line.strip().endswith(f"{ref_lower}: not found")
        or line.strip().endswith(f"{ref_lower}: not found.")
        for line in lowered.splitlines()
    )


def check_absent(image_ref, runner=subprocess.run):
    """Fail unless ``docker buildx imagetools inspect`` confirms the tag does not exist."""
    require(
        GAZEBO_TAG_REF.fullmatch(image_ref) is not None,
        f"Refusing unexpected or moving image tag: {image_ref}",
    )
    result = runner(
        ["docker", "buildx", "imagetools", "inspect", image_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        raise ValueError(f"Immutable image tag already exists: {image_ref}")
    combined = f"{result.stdout}\n{result.stderr}".strip()
    if is_absent_error(combined, image_ref, result.returncode):
        print(f"confirmed absent: {image_ref}")
        return
    raise ValueError(f"Could not confirm tag absence for {image_ref}: {combined}")


def adapter_requirements(lock_path=ROOT / "uv.lock"):
    """Return the locked Gazebo adapter wheel and its hash for the image build."""
    with Path(lock_path).open("rb") as stream:
        lock = tomllib.load(stream)
    packages = [p for p in lock.get("package", []) if p.get("name") == "livingproof-sim-gazebo"]
    require(len(packages) == 1, "uv.lock must contain exactly one livingproof-sim-gazebo package")
    wheels = packages[0].get("wheels", [])
    require(len(wheels) == 1, "livingproof-sim-gazebo must have exactly one locked wheel")
    url = wheels[0].get("url", "")
    digest = wheels[0].get("hash", "")
    require(url.startswith("https://files.pythonhosted.org/") and url.endswith(".whl"),
            "Invalid livingproof-sim-gazebo wheel URL in uv.lock")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None,
            "Invalid livingproof-sim-gazebo wheel hash in uv.lock")
    # Install by version from the package index, like the base image. A direct URL
    # writes direct_url.json, which the verifier reports as a runtime installation.
    version = packages[0].get("version", "")
    require(isinstance(version, str) and re.fullmatch(r"[0-9][A-Za-z0-9.!+_-]*", version),
            "Invalid livingproof-sim-gazebo version in uv.lock")
    return f"livingproof-sim-gazebo=={version} --hash={digest}" + "\n"


def verify_image(
    image_ref,
    expected_version,
    expected_base_digest,
    expected_base_name=None,
    expected_arch="amd64",
    runner=subprocess.run,
):
    """Check metadata and offline runtime invariants on a built or pulled Gazebo image."""
    require(VERSION.fullmatch(expected_version) is not None, "Invalid expected version")
    require(DIGEST.fullmatch(expected_base_digest) is not None, "Invalid expected base digest")
    require(expected_arch in SUPPORTED_ARCHES, f"Unsupported architecture: {expected_arch}")
    snapshot = read_snapshot()

    inspected = runner(
        ["docker", "image", "inspect", image_ref],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(inspected.stdout)[0]
    require(
        info.get("Architecture") == expected_arch,
        f"Expected {expected_arch}, got {info.get('Architecture')}",
    )
    config = info.get("Config") or {}
    require(config.get("User") == "vscode", f"Expected default user vscode, got {config.get('User')!r}")
    labels = config.get("Labels") or {}
    expected_labels = {
        "org.opencontainers.image.title": "livingproof-gazebo",
        "org.opencontainers.image.version": expected_version,
        "org.opencontainers.image.base.digest": expected_base_digest,
    }
    if expected_base_name is not None:
        expected_labels["org.opencontainers.image.base.name"] = expected_base_name
    for key, value in expected_labels.items():
        require(labels.get(key) == value, f"Label {key}: expected {value!r}, got {labels.get(key)!r}")

    probe = (
        "set -euo pipefail\n"
        'test "$(id -u)" = "1000"\n'
        'test "$(id -un)" = "vscode"\n'
        'test "$LIVINGPROOF_IMAGE_VERSION" = "$EXPECTED_VERSION"\n'
        '/opt/livingproof/bin/python -c \''
        "import importlib.metadata as m, os, livingproof, livingproof_verifier, livingproof_reporter; "
        'v = m.version("livingproof"); '
        'assert v == os.environ["EXPECTED_VERSION"], (v, os.environ["EXPECTED_VERSION"]); '
        'print("livingproof", v)\'\n'
        "/opt/livingproof/bin/python <<'PY'\nimport importlib.metadata as m, google.protobuf, gz.math7, gz.sim8\nfrom livingproof_sim import ControlledSimulator, load_sim\nsim = load_sim('gazebo')\nassert not google.protobuf.__version__.startswith('3.'), google.protobuf.__version__\nassert type(sim).__name__ == 'GazeboSimulator', type(sim)\nassert isinstance(sim, ControlledSimulator)\nassert m.distribution('livingproof-sim-gazebo').read_text('direct_url.json') is None, 'Gazebo adapter must be recorded as part of the image'\nprint('livingproof-sim-gazebo', m.version('livingproof-sim-gazebo'))\nPY\n"
        "livingproof --help >/dev/null\n"
        '/usr/bin/python3 -c \'import gz.math7, gz.sim8; print("gz.math7", gz.math7.__file__); '
        'print("gz.sim8", gz.sim8.__file__)\'\n'
        'gz_versions="$(gz sim --versions)"\n'
        'echo "gz sim --versions: $gz_versions"\n'
        'echo "$gz_versions" | grep -Eq "^8\\."\n'
        "dpkg-query -W -f='${Package}=${Version}\\n' "
        "gz-harmonic gz-sim8-cli python3-gz-math7 python3-gz-sim8\n"
        'test "$(cat /var/lib/livingproof-gazebo-apt.snapshot)" = "$EXPECTED_SNAPSHOT"\n'
        'grep -q "^deb \\[arch=${EXPECTED_ARCH} " /etc/apt/sources.list.d/gazebo-stable.list\n'
        "for tool in gh task node uv mcap jq; do\n"
        '  "$tool" --version >/dev/null\n'
        "done\n"
        'echo "verified livingproof-gazebo ok"\n'
    )
    runner(
        [
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            "none",
            "-e",
            f"EXPECTED_VERSION={expected_version}",
            "-e",
            f"EXPECTED_SNAPSHOT={snapshot}:{expected_arch}",
            "-e",
            f"EXPECTED_ARCH={expected_arch}",
            "--entrypoint",
            "bash",
            image_ref,
            "-c",
            probe,
        ],
        check=True,
    )


def verify_manifest(image_ref, runner=subprocess.run):
    """Confirm a published manifest index covers both linux/amd64 and linux/arm64."""
    require(
        GAZEBO_INDEX_REF.fullmatch(image_ref) is not None,
        f"Refusing unexpected manifest reference: {image_ref}",
    )
    inspected = runner(
        ["docker", "buildx", "imagetools", "inspect", "--raw", image_ref],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(inspected.stdout)
    require(isinstance(payload, dict), "Manifest index payload must be a JSON object")
    allowed_media = {
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    }
    require(
        payload.get("mediaType") in allowed_media,
        f"Expected multi-arch manifest index mediaType, got {payload.get('mediaType')!r}",
    )
    manifests = payload.get("manifests")
    require(isinstance(manifests, list), "Manifest index 'manifests' must be a list")
    found = {}
    for entry in manifests:
        require(isinstance(entry, dict), "Manifest index entry must be a JSON object")
        platform = entry.get("platform")
        if not isinstance(platform, dict):
            continue
        os_name = platform.get("os")
        arch = platform.get("architecture")
        if os_name != "linux" or arch not in SUPPORTED_ARCHES:
            continue
        digest = entry.get("digest") or ""
        require(
            isinstance(digest, str) and DIGEST.fullmatch(digest) is not None,
            f"Invalid digest for linux/{arch}: {digest!r}",
        )
        require(arch not in found, f"Duplicate manifest entry for linux/{arch}")
        found[arch] = digest
    require(
        set(found) == set(SUPPORTED_ARCHES),
        f"Manifest index must cover linux/amd64 and linux/arm64 (got {sorted(found)})",
    )
    require(
        len(set(found.values())) == len(SUPPORTED_ARCHES),
        "Manifest index entries must reference distinct per-platform digests",
    )
    print(f"verified manifest index ok: {image_ref} ({', '.join(f'{k}={v}' for k, v in sorted(found.items()))})")
    return found


def _write_github_output(values):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("resolve-run")
    sub.add_parser("resolve-latest")
    tag_parser = sub.add_parser("resolve-tag")
    tag_parser.add_argument("--tag", required=True)
    absent_parser = sub.add_parser("check-absent")
    absent_parser.add_argument("--image", required=True)
    manifest_parser = sub.add_parser("verify-manifest")
    manifest_parser.add_argument("--image", required=True)
    requirements_parser = sub.add_parser("adapter-requirements")
    requirements_parser.add_argument("--output", required=True)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--image", required=True)
    verify_parser.add_argument("--version", required=True)
    verify_parser.add_argument("--base-digest", required=True)
    verify_parser.add_argument("--base-name", default=None)
    verify_parser.add_argument("--arch", choices=SUPPORTED_ARCHES, default="amd64")
    args = parser.parse_args()

    try:
        if args.command == "resolve-run":
            repo_id = os.environ["GITHUB_REPOSITORY_ID"]
            require(
                os.environ.get("GITHUB_REPOSITORY") == REPO and RUN.fullmatch(repo_id),
                "Expected Living Proof repository identity",
            )
            values = resolve_run(
                os.environ["VERIFY_RUN_ID"],
                os.environ["VERIFY_RUN_ATTEMPT"],
                os.environ["SOURCE_SHA"],
                repo_id,
            )
            if not values:
                print("The completed Living Proof verification did not publish a release.")
                return
            _write_github_output(values)
            print(json.dumps(values, indent=2))
        elif args.command == "resolve-latest":
            values = resolve_latest()
            _write_github_output(values)
            print(json.dumps(values, indent=2))
        elif args.command == "resolve-tag":
            values = resolve_release_tag(args.tag)
            _write_github_output(values)
            print(json.dumps(values, indent=2))
        elif args.command == "adapter-requirements":
            Path(args.output).write_text(adapter_requirements(), encoding="utf-8")
        elif args.command == "check-absent":
            check_absent(args.image)
        elif args.command == "verify-manifest":
            verify_manifest(args.image)
        elif args.command == "verify":
            verify_image(
                args.image,
                args.version,
                args.base_digest,
                expected_base_name=args.base_name,
                expected_arch=args.arch,
            )
    except (ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
