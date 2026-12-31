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


def health_probe():
    """livingproof#494: run livingproof-health and livingproof-evaluator-health offline."""
    import hashlib
    import shutil
    import sys
    import tempfile
    from livingproof_health.recording import (
        ROBOT_OBSERVATION_SCHEMA,
        ROBOT_OBSERVATION_TOPIC,
        SIM_OBSERVATION_SCHEMA,
        SIM_OBSERVATION_TOPIC,
    )
    from livingproof_worlds import world_bytes
    from mcap.writer import Writer

    def write_mcap(path, topic, schema_name, messages):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as stream:
            writer = Writer(stream)
            writer.start()
            schema_id = writer.register_schema(name=schema_name, encoding="jsonschema", data=b"{}")
            channel_id = writer.register_channel(
                topic=topic, message_encoding="json", schema_id=schema_id
            )
            for time_ns, payload in messages:
                writer.add_message(
                    channel_id=channel_id,
                    log_time=time_ns,
                    publish_time=time_ns,
                    data=json.dumps(payload).encode("utf-8"),
                )
            writer.finish()

    # release-qualification#55: release-qualification and verification-report-template name the
    # bundled Health evaluator as {"package": "livingproof-evaluator-health", "version": ...}.
    # livingproof-verifier resolves that reference from the installed wheel's
    # livingproof-evaluator.json, which the 2.1.1 and 2.1.2 wheels omit. Running the module
    # directly (below) never exercises this, so resolve the reference the way the verifier does.
    from livingproof_verifier.runner import _load_evaluator_spec

    evaluator_health_version = metadata.version("livingproof-evaluator-health")
    resolved = _load_evaluator_spec(
        {"package": "livingproof-evaluator-health", "version": evaluator_health_version}, None
    )
    assert resolved["id"] == "livingproof-health", resolved

    health_cli = str(Path(sys.executable).parent / "livingproof-health")
    assert "livingproof-health, version " in run([health_cli, "--version"])
    assert "Usage:" in run([health_cli, "--help"])
    assert "livingproof-evaluator-health " in run(
        [sys.executable, "-m", "livingproof_evaluator_health", "--version"]
    )

    work = Path(tempfile.mkdtemp(dir="/tmp"))
    try:
        run_id = "g1-mujoco-walk-hallway"
        ev_dir = work / "evidence-manifest"
        trial_path = ev_dir / "trials" / run_id / "trial.json"
        trial_path.parent.mkdir(parents=True, exist_ok=True)
        trial_bytes = json.dumps({"end": "mission-done", "observations": []}).encode("utf-8")
        trial_path.write_bytes(trial_bytes)

        # Use a recorded copy of the installed, versioned world document. Health
        # verifies declared world evidence before interpreting contact surface roles.
        world_id, world_version = "hallway-open", "0.2.0"
        world_path = work / "world" / "world.json"
        world_path.parent.mkdir()
        world_data = world_bytes(world_id, world_version)
        world_path.write_bytes(world_data)

        manifest = {
            "format": "livingproof-hallway-evidence/2.0.0",
            "id": run_id,
            "scenario": "walk-hallway@0.2.0",
            "parameters": {"fall_base_height": 0.5, "fall_height": 0.5},
            "world": {"id": world_id, "version": world_version,
                      "sha256": hashlib.sha256(world_data).hexdigest()},
            "trial": {
                "name": run_id,
                "path": f"trials/{run_id}/trial.json",
                "sha256": hashlib.sha256(trial_bytes).hexdigest(),
                "outcome": "PASS",
            },
        }
        manifest_path = ev_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        sim_msgs = [
            (
                0,
                {
                    "step": 0,
                    "time_s": 0.0,
                    "values": {
                        "base_pose": {
                            "position": [0.0, 0.0, 0.75],
                            "quaternion": [1.0, 0.0, 0.0, 0.0],
                        },
                        "contacts": [{"geom_a": "floor", "geom_b": "left_foot", "depth": 0.001}],
                    },
                },
            ),
            (
                20_000_000,
                {
                    "step": 1,
                    "time_s": 0.02,
                    "values": {
                        "base_pose": {
                            "position": [0.05, 0.0, 0.71],
                            "quaternion": [1.0, 0.0, 0.0, 0.0],
                        },
                        "contacts": [{"geom_a": "floor", "geom_b": "left_foot", "depth": 0.001}],
                    },
                },
            ),
        ]
        rob_msgs = [
            (0, {"time_s": 0.0, "values": {"tick": 0}}),
            (20_000_000, {"time_s": 0.02, "values": {"tick": 1}}),
        ]
        write_mcap(
            work / "observation" / "sim-observations.mcap",
            SIM_OBSERVATION_TOPIC,
            SIM_OBSERVATION_SCHEMA,
            sim_msgs,
        )
        write_mcap(
            work / "observation" / "observations.mcap",
            ROBOT_OBSERVATION_TOPIC,
            ROBOT_OBSERVATION_SCHEMA,
            rob_msgs,
        )

        out_dir = work / "result"
        out_dir.mkdir()
        run([
            sys.executable, "-m", "livingproof_evaluator_health",
            str(manifest_path), "--out", str(out_dir),
        ])

        result_path = out_dir / "result.json"
        health_path = out_dir / "health.json"
        md_path = out_dir / "health.md"
        assert result_path.is_file() and health_path.is_file() and md_path.is_file()

        result = json.loads(result_path.read_text(encoding="utf-8"))
        assert result["format"] == "livingproof-evaluator-result/2.0.0", result
        assert result["evaluator"]["id"] == "livingproof-health", result
        assert "verdict" not in result and "grade" not in result, result
        assert "success_copy" in result["descriptor"], result["descriptor"]
        health_bytes = health_path.read_bytes()
        # Health 2.3.23+ grades by default (livingproof-evaluator-health#419).
        assert result.get("scenario", {}).get("verdict") == "PASS", result
        assert "advisory" not in result, result
        inputs = {item["role"]: item for item in result["inputs"]}
        assert inputs["recording"] == {
            "role": "recording",
            "uri": "observation/sim-observations.mcap",
            "sha256": hashlib.sha256(
                (work / "observation" / "sim-observations.mcap").read_bytes()
            ).hexdigest(),
        }, result["inputs"]

        # Preserve the details-file checksum check for the explicit advisory opt-in.
        advisory_dir = work / "advisory-result"
        advisory_dir.mkdir()
        run([
            sys.executable, "-m", "livingproof_evaluator_health",
            str(manifest_path), "--out", str(advisory_dir), "--advisory",
        ])
        advisory_result = json.loads((advisory_dir / "result.json").read_text(encoding="utf-8"))
        assert "verdict" not in advisory_result and "grade" not in advisory_result, advisory_result
        assert "scenario" not in advisory_result, advisory_result
        assert advisory_result["advisory"]["details_file"] == {
            "uri": "health.json",
            "sha256": hashlib.sha256((advisory_dir / "health.json").read_bytes()).hexdigest(),
        }, advisory_result["advisory"]
        facts = result["descriptor"]["facts"]
        assert all(f["state"] in ("setting", "not_checked") for f in facts), facts
        not_checked = {f["label"] for f in facts if f["state"] == "not_checked"}
        expected_not_checked = {
            "Joint torque",
            "Motor current",
            "Actuator temperature",
            "Battery state",
        }
        assert expected_not_checked <= not_checked, not_checked

        health = json.loads(health_bytes.decode("utf-8"))
        assert health["format"] == "livingproof-evaluator-health/1", health
        assert health["grading"]["mode"] == "graded", health["grading"]
        assert health["grading"]["participation"] == "grading", health["grading"]
        assert health["grading"]["verdict"] == "PASS", health["grading"]
        trial = health["trials"][0]
        assert trial["source"]["kind"] == "simulator", trial["source"]
        assert trial["source"]["stream"] == SIM_OBSERVATION_TOPIC, trial["source"]
        assert trial["source"]["engine"] == "mujoco", trial["source"]
        assert trial["threshold"]["value_m"] == 0.5, trial["threshold"]
        metrics = {m["id"]: m for m in trial["metrics"]}
        assert (metrics["min_base_height"]["status"], metrics["min_base_height"]["value"]) == (
            "recorded",
            0.71,
        ), metrics["min_base_height"]
        assert metrics["min_base_height"]["comparison"] == "above", metrics["min_base_height"]
        upright = metrics["min_upright_cosine"]
        assert (upright["status"], upright["value"]) == ("recorded", 1.0), upright
        assert (metrics["peak_tilt_deg"]["status"], metrics["peak_tilt_deg"]["value"]) == (
            "recorded",
            0.0,
        ), metrics["peak_tilt_deg"]
        assert metrics["sample_coverage"]["value"] == 2, metrics["sample_coverage"]

        md = md_path.read_text(encoding="utf-8")
        assert "fall_base_height" in md and "torque" in md, md

        # The default mode must also reject a fall or excessive tilt, and must not
        # pass a recording whose posture is missing.
        cases = [
            ("fall", "FAIL", {"position": [0.05, 0.0, 0.2], "quaternion": [1.0, 0.0, 0.0, 0.0]}),
            ("tilt", "FAIL", {
                "position": [0.05, 0.0, 0.71],
                "quaternion": [0.7071067811865476, 0.7071067811865476, 0.0, 0.0],
            }),
            ("missing", "INCONCLUSIVE", None),
        ]
        sim_path = work / "observation" / "sim-observations.mcap"
        for name, expected, pose in cases:
            case_msgs = []
            for time_ns, payload in sim_msgs:
                values = dict(payload["values"])
                if time_ns != 0 or pose is None:
                    if pose is None:
                        values.pop("base_pose", None)
                    else:
                        values["base_pose"] = pose
                case_msgs.append((time_ns, {**payload, "values": values}))
            write_mcap(sim_path, SIM_OBSERVATION_TOPIC, SIM_OBSERVATION_SCHEMA, case_msgs)
            case_dir = work / name
            case_dir.mkdir()
            run([
                sys.executable, "-m", "livingproof_evaluator_health",
                str(manifest_path), "--out", str(case_dir),
            ])
            case_result = json.loads((case_dir / "result.json").read_text(encoding="utf-8"))
            assert case_result.get("scenario", {}).get("verdict") == expected, (name, case_result)
            assert "advisory" not in case_result, (name, case_result)
            assert "success_copy" not in case_result["descriptor"], (name, case_result)

        # Declared recorded world evidence must not be silently ignored.
        world_path.unlink()
        missing_world_dir = work / "missing-world"
        missing_world_dir.mkdir()
        assert "Declared world document is missing" in run([
            sys.executable, "-m", "livingproof_evaluator_health",
            str(manifest_path), "--out", str(missing_world_dir),
        ], expected=2)
        assert not (missing_world_dir / "result.json").exists()
        world_path.write_bytes(world_data + b"\n")
        changed_world_dir = work / "changed-world"
        changed_world_dir.mkdir()
        assert "World document SHA-256 mismatch" in run([
            sys.executable, "-m", "livingproof_evaluator_health",
            str(manifest_path), "--out", str(changed_world_dir),
        ], expected=2)
        assert not (changed_world_dir / "result.json").exists()
    finally:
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
        versions["livingproof-health"] = metadata.version("livingproof-health")
        versions["livingproof-evaluator-health"] = metadata.version("livingproof-evaluator-health")
        health_probe()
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
