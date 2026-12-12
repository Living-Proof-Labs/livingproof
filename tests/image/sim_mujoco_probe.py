# SPDX-License-Identifier: Apache-2.0
"""Check that the image's MuJoCo simulator checks its setup config and trial on entry.

Fed to the image's Python on stdin by tests/image/test_development_tools.py. argv[1] is the
hallway-open world file in base64. Prints one JSON line: what a valid setup and run gave, and
what an unknown setup key and an unknown trial key gave (the error type and its key, or
"accepted").
"""
import base64
import hashlib
import json
import sys

from livingproof_sim import ContractValidationError, load_sim

raw = base64.b64decode(sys.argv[1])
world = {"spec": json.loads(raw), "sha256": hashlib.sha256(raw).hexdigest()}
config = {"trial": "probe", "world": world, "robot": None}


def attempt(call):
    try:
        call()
        return "accepted"
    except ContractValidationError as exc:
        return ["ContractValidationError", exc.key]
    except Exception as exc:  # noqa: BLE001 - the probe reports whatever an older release raises
        return [type(exc).__name__, None]


found = {}
sim = load_sim("mujoco")
sim.setup(config)
found["valid"] = len(sim.run({"steps": 2}))
found["setup_unknown_key"] = attempt(lambda: load_sim("mujoco").setup({**config, "colour": "red"}))
found["trial_unknown_key"] = attempt(lambda: sim.run({"steps": 2, "colour": "red"}))
sim.stop()
print(json.dumps(found))
