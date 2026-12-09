#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify candidate checksums, run.json, MCAP observations, and assembled report outputs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.check_sim_run as check_sim_run  # noqa: E402


class SystemRunError(Exception):
    """Raised when a system-test artifact or output fails verification."""


def check_candidate_checksums(dist_dir: Path) -> tuple[Path, str, str]:
    """Verify SHA256SUMS in ``dist_dir`` and return ``(wheel_path, sha256, version)``."""
    sums_path = dist_dir / "SHA256SUMS"
    if not sums_path.is_file():
        raise SystemRunError(f"Missing SHA256SUMS in {dist_dir}")

    entries: dict[str, str] = {}
    for lineno, raw in enumerate(sums_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+[* ]?(.+)", line)
        if not match:
            raise SystemRunError(f"Malformed SHA256SUMS line at {sums_path}:{lineno}")
        entries[Path(match.group(2)).name] = match.group(1).lower()

    if not entries:
        raise SystemRunError(f"No entries found in {sums_path}")

    for filename, expected_digest in entries.items():
        target = dist_dir / filename
        if not target.is_file():
            raise SystemRunError(f"File listed in SHA256SUMS is missing: {target}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected_digest:
            raise SystemRunError(
                f"Checksum mismatch for {filename}: expected {expected_digest}, got {actual}"
            )

    wheels = sorted(dist_dir.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemRunError(f"Expected 1 wheel in {dist_dir}, found {len(wheels)}")
    wheel = wheels[0]
    if wheel.name not in entries:
        raise SystemRunError(f"Wheel {wheel.name} is not listed in {sums_path}")

    parts = wheel.name.split("-")
    if len(parts) < 5:
        raise SystemRunError(f"Invalid wheel filename: {wheel.name}")
    return wheel, entries[wheel.name], parts[1]


def count_mcap_messages(mcap_path: Path) -> int:
    """Count messages in an MCAP file using the ``mcap`` package."""
    from mcap.reader import make_reader

    with mcap_path.open("rb") as handle:
        reader = make_reader(handle)
        return sum(1 for _ in reader.iter_messages())


def check_run(
    run_json: Path,
    *,
    expected_verdict: str,
    expected_verifier_version: str,
    expected_simulator: str = "mock",
    mcap_counter: Callable[[Path], int] | None = None,
) -> dict:
    """Validate ``run.json`` verdict, verifier_version, simulator, and per-artifact MCAPs."""
    try:
        doc = json.loads(run_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemRunError(f"Cannot read {run_json}: {exc}") from exc

    verdict = doc.get("verdict") if isinstance(doc, dict) else None
    if verdict != expected_verdict:
        raise SystemRunError(f"run.json verdict is {verdict!r}, expected {expected_verdict!r}")

    provenance = doc.get("provenance") if isinstance(doc, dict) else None
    actual_ver = provenance.get("verifier_version") if isinstance(provenance, dict) else None
    if actual_ver != expected_verifier_version:
        raise SystemRunError(
            f"provenance.verifier_version is {actual_ver!r}, expected {expected_verifier_version!r}"
        )

    try:
        check_sim_run.check(run_json, expected_simulator)
    except check_sim_run.SimCheckError as exc:
        raise SystemRunError(str(exc)) from exc

    artifacts = doc.get("artifacts") if isinstance(doc, dict) else None
    obs = [
        item for item in (artifacts if isinstance(artifacts, list) else [])
        if isinstance(item, dict) and item.get("role") == "observation"
    ]
    if not obs:
        raise SystemRunError("run.json has no observation artifacts")

    counter = mcap_counter or count_mcap_messages
    for item in obs:
        rel = item.get("path")
        if not rel or not isinstance(rel, str):
            raise SystemRunError(f"Observation artifact missing path: {item!r}")
        obs_path = run_json.parent / rel
        if not obs_path.is_file():
            raise SystemRunError(f"Observation MCAP missing on disk: {obs_path}")
        count = counter(obs_path)
        if count < 1:
            raise SystemRunError(f"Observation MCAP {rel} has {count} messages (expected >= 1)")

    return doc


def check_report(
    publish_dir: Path,
    *,
    run_id: str,
    expected_verdict: str,
    expected_verifier_version: str,
    expected_simulator: str = "mock",
    mcap_counter: Callable[[Path], int] | None = None,
) -> None:
    """Validate assembled report directory, index.json verdict, and run.json."""
    index_html = publish_dir / "index.html"
    if not index_html.is_file() or index_html.stat().st_size == 0:
        raise SystemRunError(f"Missing or empty {index_html}")
    html_text = index_html.read_text(encoding="utf-8", errors="replace")
    if "runs-list" not in html_text or "run-detail" not in html_text:
        raise SystemRunError(f"{index_html} does not contain expected report viewer elements")

    nojekyll = publish_dir / ".nojekyll"
    if not nojekyll.is_file():
        raise SystemRunError(f"Missing {nojekyll}")

    index_json = publish_dir / "index.json"
    if not index_json.is_file():
        raise SystemRunError(f"Missing {index_json}")
    try:
        index_doc = json.loads(index_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemRunError(f"Invalid JSON in {index_json}: {exc}") from exc

    runs = index_doc.get("runs") if isinstance(index_doc, dict) else None
    matches = [
        entry for entry in (runs if isinstance(runs, list) else [])
        if isinstance(entry, dict) and entry.get("id") == run_id
    ]
    if not matches:
        raise SystemRunError(f"Run {run_id!r} not listed in {index_json}")
    listed_verdict = matches[0].get("verdict")
    if listed_verdict != expected_verdict:
        raise SystemRunError(
            f"index.json lists verdict {listed_verdict!r} for {run_id!r}, "
            f"expected {expected_verdict!r}"
        )

    run_json = publish_dir / "runs" / run_id / "run.json"
    check_run(
        run_json,
        expected_verdict=expected_verdict,
        expected_verifier_version=expected_verifier_version,
        expected_simulator=expected_simulator,
        mcap_counter=mcap_counter,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_sum = sub.add_parser("checksums")
    p_sum.add_argument("dist_dir", type=Path)

    p_run = sub.add_parser("verify-run")
    p_run.add_argument("run_json", type=Path)
    p_run.add_argument("--expected-verdict", required=True)
    p_run.add_argument("--expected-verifier-version", required=True)
    p_run.add_argument("--expected-simulator", default="mock")

    p_rep = sub.add_parser("verify-report")
    p_rep.add_argument("publish_dir", type=Path)
    p_rep.add_argument("--run-id", required=True)
    p_rep.add_argument("--expected-verdict", required=True)
    p_rep.add_argument("--expected-verifier-version", required=True)
    p_rep.add_argument("--expected-simulator", default="mock")

    args = parser.parse_args(argv)
    try:
        if args.command == "checksums":
            wheel, digest, version = check_candidate_checksums(args.dist_dir)
            print(f"{wheel.name} {digest} {version}")
        elif args.command == "verify-run":
            check_run(
                args.run_json,
                expected_verdict=args.expected_verdict,
                expected_verifier_version=args.expected_verifier_version,
                expected_simulator=args.expected_simulator,
            )
        elif args.command == "verify-report":
            check_report(
                args.publish_dir,
                run_id=args.run_id,
                expected_verdict=args.expected_verdict,
                expected_verifier_version=args.expected_verifier_version,
                expected_simulator=args.expected_simulator,
            )
    except SystemRunError as exc:
        print(f"System run check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
