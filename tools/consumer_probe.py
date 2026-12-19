# SPDX-License-Identifier: Apache-2.0
"""Run inside clean consumers; the application checkout is never mounted."""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import subprocess


def run(args, expected=0):
    result = subprocess.run(args, cwd="/tmp", capture_output=True, text=True)
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result.stdout + result.stderr


def root_version():
    from livingproof.version import current_version
    from livingproof_common.versioning import read_provenance, PROVENANCE
    import livingproof
    identity, package, source = current_version()
    assert source == "recorded-build"
    saved = read_provenance(Path(livingproof.__file__).parent / PROVENANCE, "livingproof")
    assert saved and saved["identity"]["commit"]
    output = run(["livingproof", "--version"])
    assert f"livingproof, version {identity}\n" in output
    assert f"Package: {package}; identity source: recorded-build" in output
    return {"display_version": identity, "package_version": package,
            "identity_source": source, "provenance": saved}


def root_only():
    root_help = run(["livingproof", "--help"])
    assert "report" in root_help
    assert "verifier" in root_help
    assert "No packages are installed automatically" in run(
        ["livingproof", "report"], expected=1)
    assert "No packages are installed automatically" in run(
        ["livingproof", "verifier"], expected=1)


def late_review_probe():
    """livingproof-verifier#101: the image grades approved late reviews into a new revision."""
    import base64
    import io
    import shutil
    import sys
    import tempfile
    import zipfile
    from hashlib import sha256

    from livingproof_evaluator_mcp.report_reviews import compose
    from livingproof_evaluator_mcp.submit_review import FORMAT, WORKFLOW
    from livingproof_results import copy_golden, golden_run, verify_run

    work = Path(tempfile.mkdtemp(dir="/tmp"))
    results = copy_golden(work / "results")
    saved = golden_run(results)
    workflow = "https://github.com/Example/robot-reports/actions/workflows/submit-review.yml"

    def receipt(path, verdict):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+XNo0AAAAASUVORK5CYII=")
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("text/review.md", "# Review\n\n![Annotation](media/snapshot.png)\n")
            archive.writestr("text/media/snapshot.png", png)
        payload = {
            "run_id": verify_run(saved).id,
            "run_sha256": sha256((saved / "run.json").read_bytes()).hexdigest(),
            "request_id": "probe-" + verdict.lower(), "verdict": verdict,
            "rationale": "Drift observed.", "assisting_client": "claude",
            "review_bundle": base64.b64encode(package.getvalue()).decode(),
        }
        raw = json.dumps(payload).encode()
        path.mkdir()
        (path / "submitted-payload.json").write_bytes(raw)
        (path / "accepted-review.json").write_text(json.dumps({
            "format": FORMAT, "repository": "Example/robot-reports", "workflow": WORKFLOW,
            "workflow_run_id": "42", "actor": "aroller", "actor_id": "312949",
            "accepted_at": "2026-12-13T10:00:00Z", "payload_sha256": sha256(raw).hexdigest()}))
        return path

    def entries(run):
        return {entry["id"]: entry for entry in run.manifest["evaluators"]}

    # evaluator-mcp 2.11.0: the AI Agent offer is instructional and stores no verdict.
    compose(saved, work / "preview", submission_workflow=workflow)
    preview = verify_run(work / "preview")
    offer = entries(preview)["ai-agent"]
    assert offer.get("participation") == "instructional" and "verdict" not in offer, offer

    # evaluator-mcp 2.11.0 composes revision 2 through Verifier's grade-revision: an approved
    # grading FAIL review lowers the grade; results 4.8.0 stores automated_verdict and
    # predecessor_sha256.
    graded = work / "graded"
    compose(saved, graded, [receipt(work / "receipt", "FAIL")], revision=2,
            submission_workflow=workflow)
    revision = verify_run(graded)
    manifest = revision.manifest
    assert (manifest["revision"], manifest["verdict"]) == (2, "FAIL"), manifest
    assert manifest["automated_verdict"] == "PASS", manifest
    assert manifest["predecessor_sha256"] == sha256((saved / "run.json").read_bytes()).hexdigest()
    reviews = [e for e in manifest["evaluators"] if e["id"].startswith("human-review-")]
    assert [(e.get("participation"), e.get("verdict")) for e in reviews] == [("grading", "FAIL")]
    assert entries(revision)["ai-agent"].get("participation") == "instructional"

    # The image's livingproof-verifier CLI offers grade-revision and grades the same way.
    (review,) = reviews
    bundle = work / "bundle"
    prefix = f"evaluators/{review['id']}/"
    shutil.copytree(graded / prefix, bundle / prefix)
    files = [{"path": prefix + "result.json", "role": "evaluator-result",
              "title": "Review", "description": "Accepted review result."}]
    files += [{"path": f.relative_to(bundle).as_posix(), "role": "evaluator-output",
               "title": "Review file", "description": "Accepted review file."}
              for f in sorted((bundle / prefix / "output").rglob("*")) if f.is_file()]
    (bundle / "bundle.json").write_text(json.dumps([{"evaluator": review, "files": files}]))
    cli_output = work / "cli-graded"
    run([str(Path(sys.executable).parent / "livingproof-verifier"), "grade-revision",
         "--run", str(saved), "--bundle", str(bundle / "bundle.json"),
         "--output", str(cli_output)])
    cli_manifest = verify_run(cli_output).manifest
    assert (cli_manifest["revision"], cli_manifest["verdict"]) == (2, "FAIL"), cli_manifest
    assert cli_manifest["automated_verdict"] == "PASS", cli_manifest
    assert cli_manifest["predecessor_sha256"] == manifest["predecessor_sha256"]

    # reporter 5.11.0 assembles the graded revision without error.
    shutil.rmtree(saved)
    shutil.copytree(graded, saved)
    run([str(Path(sys.executable).parent / "livingproof-results"), "index", "rebuild",
         "--store", str(results)])
    site = work / "site"
    run([str(Path(sys.executable).parent / "livingproof-reporter"), "assemble",
         "--results-dir", str(results), "--output", str(site)])
    stored = json.loads((site / "runs" / revision.id / "run.json").read_text())
    # reporter 5.11.0's viewer reads stored participation and shows the original automated
    # verdict beside a graded revision's grade; earlier viewers know neither field.
    viewer = (site / "app.js").read_text()
    assert "participation" in viewer and "Automated verdict: " in viewer, (
        "assembled viewer does not read stored participation / automated_verdict")
    assert stored["automated_verdict"] == "PASS" and stored["verdict"] == "FAIL", stored
    shutil.rmtree(work)


def probe(args):
    assert platform.machine() == os.environ["COMPATIBILITY_HOST_MACHINE"]
    root_identity = root_version()
    versions = {"livingproof-common": metadata.version("livingproof-common"), "livingproof": metadata.version("livingproof"), "click": metadata.version("click")}
    if args.mode == "root":
        versions["livingproof-reporter"] = metadata.version("livingproof-reporter")
        assert versions["livingproof-reporter"] == os.environ["EXPECTED_REPORTER_VERSION"]
        assert "Usage:" in run(["livingproof", "report", "--help"])
        # #444: the shared image carries livingproof-evaluator-mcp, so its command and the
        # ai-agent report view are available without installing anything.
        versions["livingproof-evaluator-mcp"] = metadata.version("livingproof-evaluator-mcp")
        run(["livingproof", "evaluator-mcp", "status"])
        views = {ep.name for ep in metadata.entry_points(group="livingproof.evaluator_views")}
        assert "ai-agent" in views, views
        # release-qualification#23: the image carries evaluator-mcp 2.9.1 or later, which renders
        # submitted review Markdown safely on the run page and ships the review intake module.
        from livingproof_evaluator_mcp._safe_markdown import render_safe_markdown
        rendered, _ = render_safe_markdown(
            "# Review\n\n<script>alert(1)</script> [x](javascript:alert(1))\n",
            base_path="review.md", folder_prefix=".", own_outputs={})
        assert "<script>" not in rendered and "javascript:" not in rendered, rendered
        assert "&lt;script&gt;" in rendered, rendered
        import sys
        intake = subprocess.run([sys.executable, "-m", "livingproof_evaluator_mcp.submit_review"],
                                cwd="/tmp", capture_output=True, text=True,
                                env={k: v for k, v in os.environ.items() if k != "GITHUB_EVENT_PATH"})
        missing_event_error = "Review submission rejected: 'GITHUB_EVENT_PATH'"
        assert intake.returncode == 1 and intake.stderr.strip() == missing_event_error, (
            intake.returncode, intake.stdout, intake.stderr)
        late_review_probe()
    if args.mode == "debian":
        root_only()
    if args.mode == "debian":
        assert __import__("livingproof").__file__.startswith("/usr/lib/python3/dist-packages/")
        run(["python3", "/lifecycle.py", "deb", "/test-plugin"])
    record = {"build_identity": root_identity, "os": platform.freedesktop_os_release(), "architecture": platform.machine(),
              "python": platform.python_version(), "execution": "native",
              "install_method": args.mode, "versions": versions, "outcome": "PASS",
              "evidence": os.environ.get("COMPATIBILITY_EVIDENCE", "local execution")}
    Path(args.output).write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["root", "debian"])
    parser.add_argument("output")
    probe(parser.parse_args())
