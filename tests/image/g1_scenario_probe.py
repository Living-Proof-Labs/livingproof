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
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import livingproof_scenario_parameters

G1_ROOT = Path(os.environ["LIVINGPROOF_UNITREE_G1_ROOT"])
# livingproof-evaluator-scenario's own descriptor (livingproof-evaluator.json), without its media step.
# Its catalog roots are conditional: a scenario on its own world (walk-hallway 0.2.0) is graded
# through them, and the verifier fills them from the trial's specs_root and worlds_root.
SCENARIO = {
    "format": "livingproof-evaluator-implementation/1",
    "id": "livingproof-scenario",
    "kind": "scenario",
    "grading": "robot",
    "package": {"name": "livingproof-evaluator-scenario"},
    "runtime": {"python": "3.12"},
    "entrypoint": {"module": "livingproof_evaluator_scenario"},
    "arguments": [
        "{evidence_manifest}", "--out", "{result_dir}",
        {"if": "specs_root", "then": ["--specs-root", "{specs_root}"]},
        {"if": "worlds_root", "then": ["--worlds-root", "{worlds_root}"]},
    ],
    "exit_codes": {"0": "result", "1": "refused"},
    "result": "livingproof-evaluator-result/1.1.0",
}

work = Path(tempfile.mkdtemp())
(work / "hallway-open.json").write_bytes(base64.b64decode(sys.argv[1]))
# The catalog checkouts the evaluator reads, laid out as robot-capability-specs and
# livingproof-worlds are: the scenario's parameters from the installed livingproof-scenario-parameters
# and the world's bytes unchanged, so the sha256 the verifier recorded is the one it finds.
(work / "specs" / "specs" / "scenarios" / "walk-hallway").mkdir(parents=True)
shutil.copyfile(
    Path(livingproof_scenario_parameters.__file__).parent / "scenarios" / "walk-hallway" / "parameters.json",
    work / "specs" / "specs" / "scenarios" / "walk-hallway" / "parameters.json",
)
(work / "worlds" / "worlds" / "hallway-open" / "0.2.0").mkdir(parents=True)
shutil.copyfile(work / "hallway-open.json", work / "worlds" / "worlds" / "hallway-open" / "0.2.0" / "world.json")
(work / "scenario.json").write_text(json.dumps(SCENARIO))
# argv[2], when given, is a JSON object of trial keys (duration_s, command) to run instead of the
# default one-second walk.
trial_extra = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
(work / "config.json").write_text(json.dumps({
    "format": "livingproof-verifier-config/2.0.0",
    "trial": {
        "duration_s": trial_extra.pop("duration_s", 1.0),
        **trial_extra,
        "world": {"document": "hallway-open.json"},
        "specs_root": "specs",
        "worlds_root": "worlds",
        "robot_profile": str(G1_ROOT / "robot.json"),
        "configuration_profile": str(G1_ROOT / "configurations" / "stock.json"),
    },
    "evaluators": [{"descriptor": "scenario.json"}],
}))
done = subprocess.run(
    ["/opt/livingproof/bin/livingproof-verifier", "run", "--config", str(work / "config.json"),
     "--output", str(work / "out"), "--robot", "g1", "--sim", "mujoco",
     "--scenario", "walk-hallway@0.2.0"],
    capture_output=True, text=True, cwd=work,
    env={**os.environ, "HOME": str(work), "MUJOCO_GL": "egl", "PYOPENGL_PLATFORM": "egl"},
)
found = {"code": done.returncode, "stderr": done.stderr[-600:]}
for run_json in (work / "out").glob("runs/*/run.json"):
    run_dir = run_json.parent
    result = json.loads(run_json.read_text())
    found["verdict"] = result["verdict"]
    found["trial"] = result["trial"]["name"]
    # What run.json names (scenario and world) and the copies it lists, each with its sha256 as
    # listed, beside the sha256 of the catalog's own files.
    found["named"] = {key: result.get(key) for key in ("scenario", "world")}
    found["copies"] = {item["role"]: item["sha256"] for item in result["artifacts"]
                       if item["role"] in ("x-scenario-spec", "x-world")}
    found["catalog"] = {
        "x-scenario-spec": hashlib.sha256((work / "specs" / "specs" / "scenarios" / "walk-hallway"
                                           / "parameters.json").read_bytes()).hexdigest(),
        "x-world": hashlib.sha256((work / "hallway-open.json").read_bytes()).hexdigest(),
    }
    (manifest,) = run_dir.glob("evidence-manifest/manifest.json")
    recorded = json.loads(manifest.read_text())
    found["outcome"] = recorded["trial"]["outcome"]
    trial = json.loads((manifest.parent / recorded["trial"]["path"]).read_text())
    found["end"] = trial["end"]
    first, last = (item["values"]["base_pose"]["position"] for item in
                   (trial["observations"][0], trial["observations"][-1]))
    found["forward_m"] = round(last[0] - first[0], 3)
    found["start_xy"] = [round(first[0], 3), round(first[1], 3)]
    found["base_height_m"] = round(last[2], 3)
    for path in run_dir.glob("evaluators/livingproof-scenario/*.json"):
        steps = json.loads(path.read_text()).get("scenario", {}).get("steps", [])
        found["steps"] = {step["id"]: step["verdict"] for step in steps}
print(json.dumps(found))
