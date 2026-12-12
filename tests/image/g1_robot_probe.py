# SPDX-License-Identifier: Apache-2.0
"""Check the image's G1 robot and livingproof-robot against each other.

Fed to the image's Python on stdin by tests/image/test_development_tools.py, with the G1 data
the image prepared (LIVINGPROOF_UNITREE_G1_ROOT). Prints one JSON line.
"""
import json

from livingproof_robot import RobotSchemaError, validate_command, validate_observation_values
from lpl_g1.robot import make_robot

robot = make_robot()
robot.model()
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
print(json.dumps(found))
