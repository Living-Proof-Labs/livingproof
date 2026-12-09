# SPDX-License-Identifier: Apache-2.0
"""Unit tests for tools/check_system_run.py (#298)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/actions/system-test"))
import check_system_run  # noqa: E402

SIMULATOR = {
    "name": "mock",
    "distribution": "livingproof-sim",
    "version": "1.2.1",
    "entry_point": "livingproof_sim.contract:FakeSimulator",
}


def _make_run_tree(
    base: Path,
    *,
    run_id: str = "01a25820-1df9-7781-b9f7-086e1e398e46",
    verdict: str = "PASS",
    verifier_version: str = "11.3.1",
    index_verdict: str | None = None,
    include_html: bool = True,
    obs_paths: tuple[str, ...] = (
        "trials/t/observation/observations.mcap",
        "trials/t/observation/sim-observations.mcap",
    ),
) -> tuple[Path, Path]:
    run_dir = base / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for rel in obs_paths:
        p = run_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"mcap-bytes")
        artifacts.append({"role": "observation", "path": rel})

    run_json = run_dir / "run.json"
    run_json.write_text(
        json.dumps(
            {
                "id": run_id,
                "verdict": verdict,
                "provenance": {"verifier_version": verifier_version, "simulator": SIMULATOR},
                "artifacts": artifacts,
            }
        ),
        encoding="utf-8",
    )

    if include_html:
        (base / "index.html").write_text(
            '<div id="runs-list"></div><div id="run-detail"></div>',
            encoding="utf-8",
        )
    (base / ".nojekyll").write_text("", encoding="utf-8")
    (base / "index.json").write_text(
        json.dumps({"runs": [{"id": run_id, "verdict": index_verdict or verdict}]}),
        encoding="utf-8",
    )
    return run_json, base


def test_check_candidate_checksums_accepts_valid_and_rejects_tamper(tmp_path):
    whl = tmp_path / "livingproof_verifier-11.3.1-py3-none-any.whl"
    whl.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(
        f"{digest}  {whl.name}\n{'f' * 64}  livingproof_verifier-11.3.1.tar.gz\n",
        encoding="utf-8",
    )

    path, actual_digest, version = check_system_run.check_candidate_checksums(tmp_path)
    assert path == whl and actual_digest == digest and version == "11.3.1"

    # Tampered checksum fails before install.
    sums.write_text(f"{'0' * 64}  {whl.name}\n", encoding="utf-8")
    with pytest.raises(check_system_run.SystemRunError, match="Checksum mismatch"):
        check_system_run.check_candidate_checksums(tmp_path)


def test_check_run_and_report_accept_valid_and_reject_mismatches(tmp_path):
    run_json, publish = _make_run_tree(tmp_path / "good")
    check_system_run.check_report(
        publish,
        run_id="01a25820-1df9-7781-b9f7-086e1e398e46",
        expected_verdict="PASS",
        expected_verifier_version="11.3.1",
        mcap_counter=lambda _: 1,
    )

    # Wrong verifier_version fails.
    bad_ver_json, bad_ver_pub = _make_run_tree(tmp_path / "bad_ver", verifier_version="11.2.0")
    with pytest.raises(check_system_run.SystemRunError, match="provenance.verifier_version"):
        check_system_run.check_run(
            bad_ver_json,
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda _: 1,
        )

    # Wrong verdict in index.json fails.
    _, bad_rep_pub = _make_run_tree(tmp_path / "bad_rep", verdict="PASS", index_verdict="FAIL")
    with pytest.raises(check_system_run.SystemRunError, match="index.json lists verdict"):
        check_system_run.check_report(
            bad_rep_pub,
            run_id="01a25820-1df9-7781-b9f7-086e1e398e46",
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda _: 1,
        )

    # Empty MCAP in one of two observation artifacts fails.
    bad_mcap_json, _ = _make_run_tree(tmp_path / "bad_mcap")
    with pytest.raises(check_system_run.SystemRunError, match="sim-observations.mcap has 0 messages"):
        check_system_run.check_run(
            bad_mcap_json,
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda p: 0 if p.name == "sim-observations.mcap" else 2,
        )

    # Missing index.html fails.
    _, no_html_pub = _make_run_tree(tmp_path / "no_html", include_html=False)
    with pytest.raises(check_system_run.SystemRunError, match="index.html"):
        check_system_run.check_report(
            no_html_pub,
            run_id="01a25820-1df9-7781-b9f7-086e1e398e46",
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda _: 1,
        )


def test_check_run_rejects_wrong_run_verdict(tmp_path):
    run_json, _ = _make_run_tree(tmp_path, verdict="FAIL")
    with pytest.raises(check_system_run.SystemRunError, match="run.json verdict"):
        check_system_run.check_run(
            run_json,
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda _: 1,
        )


def test_check_candidate_checksums_requires_exactly_one_wheel(tmp_path):
    names = ("livingproof_verifier-11.3.1-py3-none-any.whl", "livingproof_verifier-11.3.2-py3-none-any.whl")
    lines = []
    for name in names:
        (tmp_path / name).write_bytes(b"wheel-bytes")
        lines.append(f"{hashlib.sha256(b'wheel-bytes').hexdigest()}  {name}\n")
    (tmp_path / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    with pytest.raises(check_system_run.SystemRunError, match="Expected 1 wheel"):
        check_system_run.check_candidate_checksums(tmp_path)


def test_check_report_requires_the_report_viewer_elements(tmp_path):
    _, publish = _make_run_tree(tmp_path)
    (publish / "index.html").write_text("<html>not the viewer</html>", encoding="utf-8")
    with pytest.raises(check_system_run.SystemRunError, match="report viewer elements"):
        check_system_run.check_report(
            publish,
            run_id="01a25820-1df9-7781-b9f7-086e1e398e46",
            expected_verdict="PASS",
            expected_verifier_version="11.3.1",
            mcap_counter=lambda _: 1,
        )
