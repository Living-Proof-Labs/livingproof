#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt-in local synthetic Action site proof; never installs or publishes anything."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile

ACTION = "67bbf508ef2f8249b15cb31c5cc2e1940cff256f"
INDEX = "sha256:7ddb5b5dcf1a4be00414cf13c631b51f9346f80fe5d1360af0e53e06198f964c"
IMAGE = "ghcr.io/living-proof-labs/livingproof@sha256:aab5f42644ccdf7d190b187290f05eb5aa0bc6af35bc488d9b50ccceab49f351"
REPOSITORY = "Living-Proof-Labs/verification-reports-action"


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def digests(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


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
    image = json.loads(command("docker", "image", "inspect", IMAGE))[0]
    if image["Architecture"] != "amd64" or image["Os"] != "linux":
        raise SystemExit("This proof is limited to the verified native linux/amd64 manifest.")
    if command("docker", "info", "--format", "{{.OSType}}/{{.Architecture}}") not in (
        "linux/x86_64",
        "linux/amd64",
    ):
        raise SystemExit("Native linux/amd64 Docker required; no emulation proof.")
    fixture_spec = importlib.util.spec_from_file_location(
        "site_fixture", source / "tools/site_fixture.py"
    )
    fixture = importlib.util.module_from_spec(fixture_spec)
    fixture_spec.loader.exec_module(fixture)
    with tempfile.TemporaryDirectory(prefix="action-site-runtime-") as temporary:
        root = Path(temporary)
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
        for sums in inputs.rglob("SHA256SUMS"):
            for line in sums.read_text().splitlines():
                expected, name = line.split("  ", 1)
                if hashlib.sha256((sums.parent / name).read_bytes()).hexdigest() != expected:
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
            (source / "src", "/action/src", True),
            (inputs, "/inputs", True),
            (output, "/work", False),
        ):
            run += [
                "--mount",
                f"type=bind,src={host},dst={target}" + (",readonly" if readonly else ""),
            ]
        run += [
            "--workdir",
            "/work",
            "--entrypoint",
            "/usr/bin/env",
            IMAGE,
            "-i",
            *env,
            "/bin/sh",
            "-ec",
            "command -v livingproof-capability-report; "
            "/opt/livingproof/bin/python -c 'import importlib.metadata as m; "
            'print({p:m.version(p) for p in ["livingproof","livingproof-capability-report"]})\'; '
            "exec /opt/livingproof/bin/python /action/src/site_action.py",
        ]
        subprocess.run(run, check=True)
        if before != digests(inputs):
            raise SystemExit("Consumer changed fixture inputs.")
        reports = output / "reports"
        runs = sorted(reports.glob("*/*/runs/*/run.json"))
        if len(runs) != 2:
            raise SystemExit(f"Expected two run records, got {len(runs)}.")
        index = (reports / "index.html").read_text()
        for scenario in fixture.DEFAULT_SCENARIOS[:2]:
            if scenario["variant"] not in index:
                raise SystemExit("Expected scenario missing from report index.")
        print(
            json.dumps(
                {
                    "kind": "fresh-local-synthetic-fixture",
                    "action": ACTION,
                    "runtime_index": INDEX,
                    "native_image": IMAGE,
                    "input_sha256": before,
                    "runs": len(runs),
                    "output_sha256": digests(reports),
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    main()
