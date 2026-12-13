# SPDX-License-Identifier: Apache-2.0
"""Run one trial with the image's verifier and the mock robot.

Fed to the image's Python on stdin by tests/image/test_development_tools.py.
argv[1] is the trial command as JSON. argv[2] is the evaluator: "plain" runs a stub evaluator
with no simulator; "run-integrity" runs the image's Run Integrity (livingproof-evaluator-run)
on the mock simulator. An optional argv[3] is passed as LIVINGPROOF_IMAGE_REF, the
digest-pinned reference whatever starts the container would pass; the image's own
LIVINGPROOF_IMAGE_VERSION always reaches the verifier, as it does in the image.
Prints the exit code, whether a run was written, the end of stderr, run.json's
provenance.image, and Run Integrity's run status and findings, as one JSON line.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

VERIFIER = "/opt/livingproof/bin/livingproof-verifier"
STUB = """\
import argparse, json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("manifest")
parser.add_argument("--out")
args = parser.parse_args()
Path(args.out).parent.mkdir(parents=True, exist_ok=True)
Path(args.out).write_text(json.dumps({"conclusion": "PASS"}))
"""
# The descriptor the verification report template uses for Run Integrity.
RUN_INTEGRITY = {
    "format": "livingproof-evaluator-implementation/1",
    "id": "livingproof-run-integrity",
    "kind": "integrity",
    "grading": "none",
    "package": {"name": "livingproof-evaluator-run"},
    "runtime": {"python": "3.12"},
    "entrypoint": {"module": "livingproof_evaluator_run"},
    "arguments": ["{evidence_manifest}", "--out", "{result}"],
    "exit_codes": {"0": "result", "2": "refused"},
    "result": "livingproof-evaluator-result/1.2.0",
}

command, mode = json.loads(sys.argv[1]), sys.argv[2]
image_ref = sys.argv[3] if len(sys.argv) > 3 else ""
work = Path(tempfile.mkdtemp())
(work / "manifest.json").write_text(json.dumps({"id": "image-probe"}))
trial = {
    "name": "image-probe",
    "evidence_manifest": "manifest.json",
    "duration_s": 0.2,
    "command": command,
}
args = ["--robot", "mock"]
if mode == "run-integrity":
    (work / "eval.json").write_text(json.dumps(RUN_INTEGRITY))
    trial["world"] = {"id": "hallway-open", "version": "0.1.0"}
    args += ["--sim", "mock"]
else:
    (work / "stub_eval.py").write_text(STUB)
    (work / "eval.json").write_text(json.dumps({
        "id": "stub-eval",
        "entrypoint": {"module": "stub_eval"},
        "arguments": ["{evidence_manifest}", "--out", "{result}"],
        "exit_codes": {"0": "result"},
    }))
(work / "config.json").write_text(json.dumps({
    "format": "livingproof-verifier-config/1.0.0",
    "trial": trial,
    "evaluators": [{"descriptor": "eval.json"}],
}))
done = subprocess.run(
    [VERIFIER, "run", "--config", str(work / "config.json"), "--output", str(work / "out"),
     *args],
    capture_output=True, text=True, cwd=work,
    env={
        "PATH": "/usr/bin:/bin", "HOME": str(work), "PYTHONPATH": str(work),
        **{name: os.environ[name] for name in ["LIVINGPROOF_IMAGE_VERSION"] if name in os.environ},
        **({"LIVINGPROOF_IMAGE_REF": image_ref} if image_ref else {}),
    },
)
image = None
for path in (work / "out").glob("runs/*/run.json"):
    image = json.loads(path.read_text())["provenance"].get("image")
integrity = None
for path in (work / "out").glob("runs/*/evaluators/livingproof-run-integrity/*.json"):
    result = json.loads(path.read_text())["integrity"]
    integrity = {
        "run": result["run"]["test_system_status"],
        "findings": sorted(
            finding["category"] for check in result["checks"] for finding in check["findings"]
        ),
    }
print(json.dumps({
    "code": done.returncode,
    "written": (work / "out").exists(),
    "stderr": done.stderr[-600:],
    "image": image,
    "integrity": integrity,
}))
