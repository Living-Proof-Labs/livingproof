# SPDX-License-Identifier: Apache-2.0
"""Check that the image's MuJoCo simulator checks what it is given on entry.

Fed to the image's Python on stdin by tests/image/test_development_tools.py, with the G1 data the
image prepared (LIVINGPROOF_UNITREE_G1_ROOT). argv[1] is the hallway-open world file in base64.
Prints one JSON line: what a valid setup and run gave; what an unknown setup key and an unknown
trial key gave; and, with no setup robot_model, what a second robot whose own model is broken
(it names a base body its file lacks) gave after a first robot ran, and how often each robot's
control was called; and how many observations run_with_robot returned, and how often control was
called, when the robot's control raised EndTrial on its second call. A refusal is the error type with livingproof-sim's ContractValidationError
key (None for other error types), never its message; a run that went ahead is "accepted".
"""
import base64
import hashlib
import json
import sys

from livingproof_sim import ContractValidationError, EndRequest, EndTrial, load_sim
from lpl_g1.robot import make_robot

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


class Robot:
    """A robot that holds still, described by the given robot_model mapping."""

    def __init__(self, described):
        self._described = described
        self.control_calls = 0

    def model(self):
        return self

    def to_config(self):
        return dict(self._described)

    def control(self, sensors, command):
        self.control_calls += 1
        return {}


found = {}
sim = load_sim("mujoco")
sim.setup(config)
found["valid"] = len(sim.run({"steps": 2}))
found["setup_unknown_key"] = attempt(lambda: load_sim("mujoco").setup({**config, "colour": "red"}))
found["trial_unknown_key"] = attempt(lambda: sim.run({"steps": 2, "colour": "red"}))
sim.stop()

g1 = make_robot().model().to_config()
sim = load_sim("mujoco")
sim.setup({**config, "trial": "two-robots", "robot": "g1"})
first = Robot(g1)
found["first_robot"] = len(sim.run_with_robot({"steps": 1}, first))
found["first_robot_controlled"] = first.control_calls > 0
second = Robot({**g1, "base_body": "no-such-body"})
found["second_robot_broken_model"] = attempt(lambda: sim.run_with_robot({"steps": 1}, second))
found["second_robot_control_calls"] = second.control_calls
sim.stop()


class EndingRobot(Robot):
    """A robot whose runner ends the trial with EndTrial on the second control call."""

    def control(self, sensors, command):
        self.control_calls += 1
        if self.control_calls == 2:
            raise EndTrial(EndRequest(reason="mission-done", tick=2))
        return {}


sim = load_sim("mujoco")
sim.setup({**config, "trial": "ended", "robot": "g1"})
ending = EndingRobot(g1)
found["ended_observations"] = len(sim.run_with_robot({"steps": 5}, ending))
found["ended_control_calls"] = ending.control_calls
sim.stop()
print(json.dumps(found))
