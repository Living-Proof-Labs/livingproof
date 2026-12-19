# SPDX-License-Identifier: Apache-2.0
"""Resolve and evaluate all four round-trip scenarios with no specs_root or worlds_root.

Fed to the image's Python on stdin by tests/image/test_development_tools.py. Runs the image's
livingproof-verifier and livingproof-evaluator-scenario offline against Unitree G1 (playground)
and MuJoCo using only the installed livingproof-scenario-parameters and livingproof-worlds
packages — matching release qualification's no-specs_root path (#455). Prints one JSON line
keyed by scenario ref.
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
            boundary_items = [
                item
                for item in recorded_run["artifacts"]
                if item["role"] == "x-boundary-check"
            ]
            if len(boundary_items) == 1:
                boundary_doc = json.loads(
                    (run_dir / boundary_items[0]["path"]).read_text()
                )
                entry["boundary_status"] = boundary_doc.get("status")
            (manifest,) = run_dir.glob("evidence-manifest/manifest.json")
            recorded = json.loads(manifest.read_text())
            entry["outcome"] = recorded["trial"]["outcome"]
            trial = json.loads((manifest.parent / recorded["trial"]["path"]).read_text())
            entry["end"] = trial["end"]
            eval_dir = run_dir / "evaluators" / "livingproof-scenario"
            map_path = eval_dir / "output" / "path-map.svg"
            map_items = [
                item
                for item in recorded_run["artifacts"]
                if item["role"] == "evaluator-output"
                and item.get("path") == "evaluators/livingproof-scenario/output/path-map.svg"
            ]
            if map_path.is_file() and len(map_items) == 1:
                map_bytes = map_path.read_bytes()
                entry["path_map_ok"] = (
                    len(map_bytes) > 0
                    and hashlib.sha256(map_bytes).hexdigest() == map_items[0]["sha256"]
                )
            else:
                entry["path_map_ok"] = False
            eval_docs = []
            for path in sorted(eval_dir.glob("*.json")):
                doc = json.loads(path.read_text())
                if doc.get("format") == "livingproof-evaluator-result/1.1.0":
                    eval_docs.append(doc)
            entry["eval_result_count"] = len(eval_docs)
            if len(eval_docs) == 1:
                steps = eval_docs[0].get("scenario", {}).get("steps", [])
                entry["steps"] = {step["id"]: step["verdict"] for step in steps}
        results[ref] = entry

print(json.dumps(results))
