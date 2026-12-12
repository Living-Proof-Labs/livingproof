# SPDX-License-Identifier: Apache-2.0
"""Walk the image's G1 robot down the walk-hallway scenario in the image's MuJoCo simulator, and
grade the recorded trial with the image's scenario evaluator.

Fed to the image's Python on stdin by tests/image/test_development_tools.py, with the G1 data the
image prepared (LIVINGPROOF_UNITREE_G1_ROOT). argv[1] is the hallway-open world file in base64,
so its bytes, and so its sha256, arrive unchanged. The trial is cut to one second. Prints one JSON
line: the verifier's exit code and verdict, the trial outcome and end, how far the base moved,
and the scenario evaluator's step verdicts.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

G1_ROOT = Path(os.environ["LIVINGPROOF_UNITREE_G1_ROOT"])
# livingproof-evaluator-scenario's own descriptor (livingproof-evaluator.json), without its media step.
SCENARIO = {
    "format": "livingproof-evaluator-implementation/1",
    "id": "livingproof-scenario",
    "kind": "scenario",
    "grading": "robot",
    "package": {"name": "livingproof-evaluator-scenario"},
    "runtime": {"python": "3.12"},
    "entrypoint": {"module": "livingproof_evaluator_scenario"},
    "arguments": ["{evidence_manifest}", "--out", "{result_dir}"],
    "exit_codes": {"0": "result", "1": "refused"},
    "result": "livingproof-evaluator-result/1.1.0",
}

work = Path(tempfile.mkdtemp())
(work / "hallway-open.json").write_bytes(base64.b64decode(sys.argv[1]))
(work / "manifest.json").write_text(json.dumps({"id": "g1-hallway"}))
(work / "scenario.json").write_text(json.dumps(SCENARIO))
(work / "config.json").write_text(json.dumps({
    "format": "livingproof-verifier-config/1.0.0",
    "trial": {
        "name": "g1-hallway",
        "evidence_manifest": "manifest.json",
        "duration_s": 1.0,
        "world": {"document": "hallway-open.json"},
        "robot_profile": str(G1_ROOT / "robot.json"),
        "configuration_profile": str(G1_ROOT / "configurations" / "stock.json"),
    },
    "evaluators": [{"descriptor": "scenario.json"}],
}))
done = subprocess.run(
    ["/opt/livingproof/bin/livingproof-verifier", "run", "--config", str(work / "config.json"),
     "--output", str(work / "out"), "--robot", "g1", "--sim", "mujoco",
     "--scenario", "walk-hallway@0.1.0"],
    capture_output=True, text=True, cwd=work,
    env={**os.environ, "HOME": str(work), "MUJOCO_GL": "egl", "PYOPENGL_PLATFORM": "egl"},
)
found = {"code": done.returncode, "stderr": done.stderr[-600:]}
for run_json in (work / "out").glob("runs/*/run.json"):
    run_dir = run_json.parent
    found["verdict"] = json.loads(run_json.read_text())["verdict"]
    (manifest,) = run_dir.glob("trials/*/evidence-manifest/manifest.json")
    recorded = json.loads(manifest.read_text())
    found["outcome"] = recorded["trial"]["outcome"]
    trial = json.loads((manifest.parent / recorded["trial"]["path"]).read_text())
    found["end"] = trial["end"]
    first, last = (item["values"]["base_pose"]["position"] for item in
                   (trial["observations"][0], trial["observations"][-1]))
    found["forward_m"] = round(last[0] - first[0], 3)
    found["base_height_m"] = round(last[2], 3)
    for path in run_dir.glob("evaluators/livingproof-scenario/*.json"):
        steps = json.loads(path.read_text()).get("scenario", {}).get("steps", [])
        found["steps"] = {step["id"]: step["verdict"] for step in steps}
print(json.dumps(found))
