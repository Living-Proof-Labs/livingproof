# SPDX-License-Identifier: Apache-2.0
"""Run the system-test fixture config with the image's verifier, the mock robot and simulator.

Fed to the image's Python on stdin by tests/image/test_development_tools.py. argv[1] is
.github/actions/system-test/config.json in base64, so its bytes arrive unchanged. The config's
placeholder evaluator is replaced, as the system test's evaluators input does, by a stub evaluator
passed with --evaluator. Prints one JSON line: the verifier's exit code, whether a run was written,
the end of stderr, and run.json's verdict and trial name.
"""
import base64
import json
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

work = Path(tempfile.mkdtemp())
(work / "config.json").write_bytes(base64.b64decode(sys.argv[1]))
(work / "stub_eval.py").write_text(STUB)
(work / "eval.json").write_text(json.dumps({
    "id": "stub-eval",
    "entrypoint": {"module": "stub_eval"},
    "arguments": ["{evidence_manifest}", "--out", "{result}"],
    "exit_codes": {"0": "result"},
}))
done = subprocess.run(
    [VERIFIER, "run", "--config", str(work / "config.json"), "--output", str(work / "out"),
     "--robot", "mock", "--sim", "mock", "--evaluator", str(work / "eval.json")],
    capture_output=True, text=True, cwd=work,
    env={"PATH": "/usr/bin:/bin", "HOME": str(work), "PYTHONPATH": str(work)},
)
found = {"code": done.returncode, "written": (work / "out").exists(), "stderr": done.stderr[-600:]}
for path in (work / "out").glob("runs/*/run.json"):
    result = json.loads(path.read_text())
    found["verdict"] = result["verdict"]
    found["trial"] = result["trial"]["name"]
print(json.dumps(found))
