# SPDX-License-Identifier: Apache-2.0
"""Check the image's G1 robot and livingproof-robot against each other.

Fed to the image's Python on stdin by tests/image/test_development_tools.py, with the G1 data
the image prepared (LIVINGPROOF_UNITREE_G1_ROOT). Prints one JSON line.
"""
import json
from decimal import Decimal

from livingproof_robot import RobotSchemaError, validate_command, validate_observation_values
from livingproof_sim import ContractValidationError, validate_targets
from lpl_g1.robot import make_robot

robot = make_robot()
model = robot.model()
values = robot.observe().values
validate_observation_values(values)
found = {"observe": sorted(values)}
try:
    robot.apply({"gait": "walk"})
    found["apply"] = "accepted"
except RobotSchemaError:
    found["apply"] = "refused"
try:
    validate_command({"velocity_command": [10**400, 0, 0]})
    found["huge"] = "accepted"
except RobotSchemaError as exc:
    found["huge"] = exc.key
# livingproof-robot 3 refuses a non-finite Decimal like a non-finite float; 2.1 accepts it.
found["decimal"] = {}
for text in ("NaN", "sNaN", "Infinity"):
    try:
        validate_command({"velocity_command": [Decimal(text), 0, 0]})
        found["decimal"][text] = "accepted"
    except RobotSchemaError as exc:
        found["decimal"][text] = exc.key
# livingproof-robot 4 refuses a complex value and a finite Decimal too big for a float; 3 accepts
# both.
found["unfloatable"] = {}
for name, value in (("complex('nan')", complex("nan")), ("Decimal('1E+400')", Decimal("1E+400"))):
    try:
        validate_command({"velocity_command": [value, 0, 0]})
        found["unfloatable"][name] = "accepted"
    except RobotSchemaError as exc:
        found["unfloatable"][name] = exc.key
# The image's livingproof-sim checks a robot's targets against the robot model's actuators.
try:
    validate_targets({"no-such-joint": 0.0}, model.to_config())
    found["sim_targets"] = "accepted"
except ContractValidationError as exc:
    found["sim_targets"] = [exc.key, exc.unknown]
# livingproof-sim 4 refuses a complex or NaN Decimal target for a real actuator with
# ContractValidationError naming it; sim 3 raises a raw TypeError or InvalidOperation.
actuator = model.to_config()["actuators"][0]
found["sim_actuator"] = actuator
found["sim_unfloatable"] = {}
for name, value in (("complex('nan')", complex("nan")), ("Decimal('NaN')", Decimal("NaN")),
                    ("Decimal('sNaN')", Decimal("sNaN"))):
    try:
        validate_targets({actuator: value}, model.to_config())
        found["sim_unfloatable"][name] = "accepted"
    except ContractValidationError as exc:
        found["sim_unfloatable"][name] = [type(exc).__name__, exc.key]
    except Exception as exc:
        found["sim_unfloatable"][name] = [type(exc).__name__, None]
print(json.dumps(found))
