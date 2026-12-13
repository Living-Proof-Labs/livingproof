# SPDX-License-Identifier: Apache-2.0
"""Run a trial with the image's verifier, then save and assemble it with the image's results and reporter.

Fed to the image's Python on stdin by tests/image/test_development_tools.py. The verifier, the
livingproof-results command and the reporter come from the directory of the Python that runs this.
Assembles the run the verifier wrote, then assembles a copy whose first artifact has role "trial".
Prints the exit codes, whether anything was written, whether the assembled copy holds the run's
provenance.image, the reporter's requirement on livingproof-results and the installed
livingproof-results version, as one JSON line.
"""
import importlib.metadata as metadata
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.executable).parent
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
REF = "ghcr.io/living-proof-labs/livingproof:1.2.3@sha256:" + "ab" * 32

work = Path(tempfile.mkdtemp())
(work / "manifest.json").write_text(json.dumps({"id": "image-probe"}))
(work / "stub_eval.py").write_text(STUB)
(work / "eval.json").write_text(json.dumps({
    "id": "stub-eval",
    "entrypoint": {"module": "stub_eval"},
    "arguments": ["{evidence_manifest}", "--out", "{result}"],
    "exit_codes": {"0": "result"},
}))
(work / "config.json").write_text(json.dumps({
    "format": "livingproof-verifier-config/1.0.0",
    "trial": {
        "name": "image-probe",
        "evidence_manifest": "manifest.json",
        "duration_s": 0.2,
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "evaluators": [{"descriptor": "eval.json"}],
}))
ran = subprocess.run(
    [BIN / "livingproof-verifier", "run", "--config", work / "config.json",
     "--output", work / "results", "--robot", "mock"],
    capture_output=True, text=True, cwd=work,
    env={"PATH": "/usr/bin:/bin", "HOME": str(work), "PYTHONPATH": str(work),
         "LIVINGPROOF_IMAGE_VERSION": "1.2.3", "LIVINGPROOF_IMAGE_REF": REF},
)


def assemble(results, site):
    done = subprocess.run(
        [BIN / "livingproof-reporter", "assemble", "--results-dir", results, "--output", site],
        capture_output=True, text=True, cwd=work, env={"PATH": "/usr/bin:/bin", "HOME": str(work)},
    )
    return done.returncode, Path(site).exists()


out = {"verifier": ran.returncode, "stderr": ran.stderr[-600:]}
if ran.returncode == 0:
    out["assemble"], out["assembled"] = assemble(work / "results", work / "site")
    stored = [json.loads(path.read_text()) for path in (work / "site/runs").glob("*/run.json")]
    out["image"] = [run["provenance"].get("image") for run in stored]
    shutil.copytree(work / "results", work / "trial-role")
    path, = (work / "trial-role/runs").glob("*/run.json")
    run = json.loads(path.read_text())
    run["artifacts"][0]["role"] = "trial"
    path.write_text(json.dumps(run))
    out["assemble_trial_role"], out["assembled_trial_role"] = assemble(
        work / "trial-role", work / "trial-site")
out["reporter_requires"] = metadata.requires("livingproof-reporter") or []
out["results"] = metadata.version("livingproof-results")
print(json.dumps(out))
