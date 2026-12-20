# SPDX-License-Identifier: Apache-2.0
"""Resolve the four installed round-trip scenarios and record the G1 support decision.

Fed to the image's Python on stdin by tests/image/test_development_tools.py. Uses only the
installed scenario and world catalogs, matching release qualification's no-specs_root path
(#455). The G1 does not declare the return scenarios, so these runs must not drive it.
"""
import hashlib
import importlib.metadata
import json
import os
import subprocess
import tempfile
from pathlib import Path

import livingproof_scenario_parameters
import livingproof_worlds

SCENARIOS = [
    ("walk-hallway-turn-return@0.1.0", "hallway-open", "0.2.0"),
    ("walk-hallway-backward-return@0.1.0", "hallway-open", "0.2.0"),
    ("walk-corner-turn-return@0.1.0", "hallway-corner", "0.3.0"),
    ("walk-corner-backward-return@0.1.0", "hallway-corner", "0.3.0"),
]

g1_version = importlib.metadata.version("livingproof-unitree-g1")
mujoco_version = importlib.metadata.version("livingproof-sim-mujoco")
evaluator_version = importlib.metadata.version("livingproof-evaluator-scenario")
scenarios_root = Path(livingproof_scenario_parameters.__file__).parent / "scenarios"

results = {}
for ref, world_id, world_version in SCENARIOS:
    scenario_id = ref.split("@", 1)[0]
    spec_bytes = (scenarios_root / scenario_id / "parameters.json").read_bytes()
    spec_doc = json.loads(spec_bytes)
    world_raw = livingproof_worlds.world_bytes(world_id, world_version)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        config_path = work / "config.json"
        out_dir = work / "out"
        config_path.write_text(
            json.dumps(
                {
                    "format": "livingproof-verifier-config/2.0.0",
                    "trial": {
                        "robot": f"unitree-g1@{g1_version}",
                        "sim": f"mujoco@{mujoco_version}",
                        "configuration": "playground",
                        "scenario": ref,
                        "world": {"id": world_id, "version": world_version},
                        "duration_s": 0.2,
                    },
                    "evaluators": [
                        {
                            "package": "livingproof-evaluator-scenario",
                            "version": evaluator_version,
                        }
                    ],
                }
            )
        )
        done = subprocess.run(
            [
                "/opt/livingproof/bin/livingproof-verifier",
                "run",
                "--config",
                str(config_path),
                "--output",
                str(out_dir),
            ],
            capture_output=True,
            text=True,
            cwd=work,
            timeout=60,
            env={
                **os.environ,
                "HOME": str(work),
                "MUJOCO_GL": "egl",
                "PYOPENGL_PLATFORM": "egl",
            },
        )
        entry = {
            "code": done.returncode,
            "stderr": done.stderr[-600:],
            "expected_steps": [check["evaluator"] for check in spec_doc["checks"]],
            "catalog": {
                "x-scenario-spec": hashlib.sha256(spec_bytes).hexdigest(),
                "x-world": hashlib.sha256(world_raw).hexdigest(),
            },
        }
        run_jsons = list(out_dir.glob("runs/*/run.json"))
        entry["run_count"] = len(run_jsons)
        if len(run_jsons) == 1:
            run_json = run_jsons[0]
            run_dir = run_json.parent
            recorded_run = json.loads(run_json.read_text())
            entry["verdict"] = recorded_run["verdict"]
            entry["named"] = {
                key: recorded_run.get(key) for key in ("scenario", "world")
            }
            entry["copies"] = {
                item["role"]: item["sha256"]
                for item in recorded_run["artifacts"]
                if item["role"] in ("x-scenario-spec", "x-world")
            }
            entry["artifact_roles"] = sorted(item["role"] for item in recorded_run["artifacts"])
            entry["evaluators"] = recorded_run["evaluators"]
            entry["preconditions"] = recorded_run["preconditions"]
            (manifest,) = run_dir.glob("evidence-manifest/manifest.json")
            recorded = json.loads(manifest.read_text())
            entry["manifest_has_trial"] = "trial" in recorded
            entry["manifest_trials"] = recorded["trials"]
            entry["manifest_preconditions"] = recorded["preconditions"]
        results[ref] = entry

print(json.dumps(results))
