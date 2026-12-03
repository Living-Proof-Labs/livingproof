#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt-in local synthetic Action site proof; never installs or publishes anything."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import stat
import subprocess
import tempfile

ACTION = "67bbf508ef2f8249b15cb31c5cc2e1940cff256f"
INDEX = "sha256:8428108a47adea658c177fe453550045bf875e770ca4986a6a43aa81450422a0"
EXPECTED_VERSIONS = {
    "livingproof": "2.2.23",
    "livingproof-capability-report": "5.0.12",
    "jsonschema": "4.26.0",
    "livingproof-common": "1.0.57",
}
REGISTRY = "ghcr.io/living-proof-labs/livingproof"
REPOSITORY = "Living-Proof-Labs/verification-reports-action"


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def regular_bytes(root):
    """Read via directory FDs: reject links/devices, including linked directories."""
    result = {}

    def visit(fd, prefix):
        for name in sorted(os.listdir(fd)):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            path = prefix + name
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    visit(child, path + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(child, "rb") as stream:
                    actual = os.fstat(stream.fileno())
                    if not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1:
                        raise ValueError("Nonregular or linked file: " + path)
                    result[path] = stream.read()
            else:
                raise ValueError("Nonregular or linked file: " + path)

    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        visit(fd, "")
    finally:
        os.close(fd)
    return result


def digests(root):
    return {name: hashlib.sha256(data).hexdigest() for name, data in regular_bytes(root).items()}


def stage_source(repository, destination, revision=ACTION):
    """Only Git blobs enter fresh staging; worktree/ignored caches are never imported."""
    git = ["git", "--no-replace-objects", "-C", str(repository)]
    entries = subprocess.check_output(
        [*git, "ls-tree", "-rz", revision, "--", "src", "tools/site_fixture.py"]
    ).split(b"\0")
    for entry in filter(None, entries):
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, oid = metadata.decode().split()
        path = raw_path.decode()
        parts = Path(path).parts
        if (
            mode not in ("100644", "100755")
            or kind != "blob"
            or Path(path).is_absolute()
            or ".." in parts
            or "__pycache__" in parts
            or path.endswith((".pyc", ".pyo"))
        ):
            raise ValueError("Unsafe Git source entry: " + path)
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(subprocess.check_output([*git, "cat-file", "blob", oid]))
    if not (destination / "src/site_action.py").is_file():
        raise ValueError("Missing real site consumer")
    regular_bytes(destination)


def native_image(platform):
    raw = Path(__file__).with_name("action_site_runtime_index.json").read_bytes()
    if "sha256:" + hashlib.sha256(raw).hexdigest() != INDEX:
        raise ValueError("Runtime index bytes do not match reviewed immutable digest")
    architecture = {
        "linux/x86_64": "amd64",
        "linux/amd64": "amd64",
        "linux/aarch64": "arm64",
        "linux/arm64": "arm64",
    }.get(platform)
    if architecture is None:
        raise ValueError("Native Linux amd64 or arm64 required; no emulation proof")
    manifests = json.loads(raw)["manifests"]
    if len(manifests) != 2 or {m["platform"]["architecture"] for m in manifests} != {
        "amd64",
        "arm64",
    }:
        raise ValueError("Expected independently verified two-architecture index")
    selected = [
        m for m in manifests if m["platform"] == {"os": "linux", "architecture": architecture}
    ]
    if len(selected) != 1:
        raise ValueError("Missing or ambiguous native platform manifest")
    return architecture, REGISTRY + "@" + selected[0]["digest"]



def checked_versions(raw):
    installed = json.loads(raw)
    if installed != EXPECTED_VERSIONS:
        raise ValueError("Unexpected installed runtime versions: " + repr(installed))
    return installed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action-source", required=True, type=Path)
    args = parser.parse_args()
    source = args.action_source.resolve()
    if os.getuid() == 0:
        raise SystemExit("Run as a non-root user; this smoke never grants container privileges.")
    if command("git", "-C", str(source), "rev-parse", "HEAD") != ACTION:
        raise SystemExit("Action checkout must be the exact reviewed #159 head.")
    if command("git", "-C", str(source), "status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("Action checkout must be clean.")
    architecture, image_ref = native_image(
        command("docker", "info", "--format", "{{.OSType}}/{{.Architecture}}")
    )
    host_architecture, _ = native_image(platform.system().lower() + "/" + platform.machine())
    if host_architecture != architecture:
        raise SystemExit("Docker daemon and native host architectures differ.")
    image = json.loads(command("docker", "image", "inspect", image_ref))[0]
    if image["Architecture"] != architecture or image["Os"] != "linux":
        raise SystemExit("Installed image does not match the bound native manifest")
    with tempfile.TemporaryDirectory(prefix="action-site-runtime-") as temporary:
        root = Path(temporary)
        staged = root / "source"
        stage_source(source, staged)
        fixture_spec = importlib.util.spec_from_file_location(
            "site_fixture", staged / "tools/site_fixture.py"
        )
        fixture = importlib.util.module_from_spec(fixture_spec)
        fixture_spec.loader.exec_module(fixture)
        inputs, output = root / "inputs", root / "output"
        output.mkdir()
        # Two existing authored scenarios; synthetic media and provenance, not G1 evidence.
        fixture.write(
            inputs,
            run_id="100",
            created="2026-12-03T00:00:00Z",
            repository=REPOSITORY,
            commit=ACTION,
            tag=None,
            scenarios=fixture.DEFAULT_SCENARIOS[:2],
        )
        before = digests(inputs)
        if len(before) != 14:
            raise SystemExit("Expected the same 14 files from the two reviewed fixtures.")
        input_bytes = regular_bytes(inputs)
        for path, data in input_bytes.items():
            if Path(path).name == "SHA256SUMS":
                for line in data.decode().splitlines():
                    expected, name = line.split("  ", 1)
                    target = str(Path(path).parent / name)
                    if target not in before or before[target] != expected:
                        raise SystemExit("Local fixture checksum mismatch.")
        env = [
            "PATH=/opt/livingproof/bin:/usr/bin:/bin",
            "HOME=/work",
            "PYTHONDONTWRITEBYTECODE=1",
            "GITHUB_WORKSPACE=/work",
            f"GITHUB_REPOSITORY={REPOSITORY}",
            "GITHUB_RUN_ID=100",
            "GITHUB_EVENT_NAME=push",
            "INPUT_RUNS_DIR=/inputs",
            "INPUT_OUTPUT_DIR=reports",
            "INPUT_EVIDENCE_RETENTION_DAYS=7",
            "INPUT_RESTORE_HISTORY=false",
            "INPUT_UPLOAD_ARTIFACT=false",
        ]
        run = [
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "128",
            "--memory",
            "1g",
            "--cpus",
            "2",
        ]
        for host, target, readonly in (
            (staged / "src", "/action/src", True),
            (inputs, "/inputs", True),
            (output, "/work", False),
        ):
            run += [
                "--mount",
                f"type=bind,src={host},dst={target}" + (",readonly" if readonly else ""),
            ]
        version_probe = (
            "import importlib.metadata as m,json; "
            f"print(json.dumps({{p:m.version(p) for p in {tuple(EXPECTED_VERSIONS)!r}}}))"
        )
        run += [
            "--workdir",
            "/work",
            "--entrypoint",
            "/usr/bin/env",
            image_ref,
            "-i",
            *env,
            "/bin/sh",
            "-ec",
            "command -v livingproof-capability-report; "
            "/opt/livingproof/bin/python -c " + shlex.quote(version_probe) +
            " > /work/installed-versions.json; " +
            "exec /opt/livingproof/bin/python /action/src/site_action.py",
        ]
        subprocess.run(run, check=True)
        if before != digests(inputs):
            raise SystemExit("Consumer changed fixture inputs.")
        reports = output / "reports"
        output_bytes = regular_bytes(output)
        runs = [
            p
            for p in output_bytes
            if len(Path(p).parts) == 6 and p.endswith("/run.json") and Path(p).parts[3] == "runs"
        ]
        if len(runs) != 2:
            raise SystemExit(f"Expected two run records, got {len(runs)}.")
        index = output_bytes["reports/index.html"].decode()
        scenarios = [scenario["variant"] for scenario in fixture.DEFAULT_SCENARIOS[:2]]
        for scenario in scenarios:
            if scenario not in index:
                raise SystemExit("Expected scenario missing from report index.")
        print(
            json.dumps(
                {
                    "kind": "fresh-local-synthetic-fixture",
                    "action": ACTION,
                    "runtime_index": INDEX,
                    "native_image": image_ref,
                    "native_platform": "linux/" + architecture,
                    "installed_versions": checked_versions(output_bytes["installed-versions.json"]),
                    "outcome": "passed",
                    "inputs_unchanged": True,
                    "input_sha256": before,
                    "runs": len(runs),
                    "scenarios": scenarios,
                    "output_sha256": digests(reports),
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    main()
