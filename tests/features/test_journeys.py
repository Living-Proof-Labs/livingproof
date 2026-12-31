# SPDX-License-Identifier: Apache-2.0
"""Black-box scenarios: only release fixture data is mounted into fresh consumers."""
import os
import platform
from pathlib import Path
import shlex
import subprocess
import tomllib

from pytest_bdd import given, parsers, scenarios, then, when

ROOT = Path(__file__).resolve().parents[2]
scenarios("installed.feature")


@given(parsers.parse("the {variant} installed image"), target_fixture="consumer")
def consumer(variant):
    assert variant in ("runtime", "fixture")
    wheel, = (ROOT / "dist").glob("livingproof-*.whl")
    version = wheel.name.split("-")[1]
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    suffix = ""
    return {"image": f"ghcr.io/living-proof-labs/livingproof:{version}{suffix}-{arch}", "fixture": variant == "fixture"}


@when(parsers.parse('I run "{command}"'))
def invoke(consumer, command):
    args = shlex.split(command)
    assert args.pop(0) == "livingproof"
    fixture = ROOT / "artifacts/test-plugin"
    assert fixture.is_dir(), "Build the local test plugin first"
    invocation = ["docker", "run", "--rm", "--network=none",
                  "--tmpfs", "/tmp", "-v", f"{fixture}:/test-plugin:ro",
                  "-v", f"{ROOT}/tools/plugin_fixture.py:/plugin_fixture.py:ro"]
    if consumer["fixture"]:
        invocation += ["--entrypoint", "sh", consumer["image"], "-c",
                       "python -m pip install --no-index $(python /plugin_fixture.py wheel /test-plugin) >/dev/null && exec livingproof " + shlex.join(args)]
    else:
        invocation += ["--read-only", consumer["image"], *args]
    result = subprocess.run(invocation, capture_output=True, text=True, timeout=60)
    consumer["result"] = result
    print(f"$ {command}\nimage: {consumer['image']}\nexit: {result.returncode}\n"
          f"{result.stdout}{result.stderr}")


# No -e MUJOCO_GL here: the image itself must select the offscreen backend.
RENDER_SCENE = """
import mujoco
model = mujoco.MjModel.from_xml_string(
    '<mujoco><visual><global offwidth="64" offheight="48"/></visual><worldbody>'
    '<light pos="0 0 3"/><geom type="sphere" size="0.3" rgba="1 0 0 1"/>'
    '</worldbody></mujoco>')
data = mujoco.MjData(model)
mujoco.mj_forward(model, data)
renderer = mujoco.Renderer(model, height=48, width=64)
renderer.update_scene(data)
pixels = renderer.render()
assert pixels.shape == (48, 64, 3) and pixels.any(), pixels.shape
print(f"rendered {pixels.shape[1]}x{pixels.shape[0]} non-blank pixels")
"""


@when("I render a small MuJoCo scene offscreen")
def render_offscreen(consumer):
    invocation = ["docker", "run", "--rm", "--network=none", "--read-only", "--tmpfs", "/tmp",
                  "--entrypoint", "python", consumer["image"], "-c", RENDER_SCENE]
    result = subprocess.run(invocation, capture_output=True, text=True, timeout=60)
    consumer["result"] = result
    print(f"$ python -c RENDER_SCENE\nimage: {consumer['image']}\nexit: {result.returncode}\n"
          f"{result.stdout}{result.stderr}")


# Names, not versions: g1, go1, t1 and mujoco must resolve, and the mock robot and simulator stay.
RESOLVE_PROVIDERS = """
from hashlib import sha256 as digest_bytes
from importlib.metadata import entry_points, version
import json
import os
from pathlib import Path
from xml.etree import ElementTree

from packaging.version import Version
from livingproof_robot import load_robot
from livingproof_sim import load_sim
from livingproof_worlds import world_bytes
from lpl_g1 import controller as g1_controller
from lpl_g1.controller import MODEL, POLICY, pinned
from lpl_go1 import controller as go1_controller
from lpl_t1 import controller as t1_controller
from lpl_g1.pins import sha256

robots = sorted(ep.name for ep in entry_points(group="livingproof.robots"))
sims = sorted(ep.name for ep in entry_points(group="livingproof.sims"))
print("robots", *robots)
print("sims", *sims)
assert "g1" in robots, robots
assert "go1" in robots, robots
assert "t1" in robots, robots
assert "mock" in robots, robots
assert "mujoco" in sims, sims
assert "mock" in sims, sims

floors = {
    "livingproof-unitree-g1": "5.6.17",
    "livingproof-unitree-go1": "4.6.14",
    "livingproof-booster-t1": "4.6.12",
    "livingproof-sim-mujoco": "5.1.0",
    "livingproof-verifier": "11.5.0",
    "livingproof-sim": "1.5.0",
}
for name, floor in floors.items():
    found = version(name)
    assert Version(found) >= Version(floor), (name, found, floor)

robot = load_robot("g1")
mock_robot = load_robot("mock")
simulator = load_sim("mujoco")
mock_simulator = load_sim("mock")
print("resolved g1", type(robot).__name__)
# Go1 and T1 ship prepared (release-qualification#19): each resolves by name and serves a model
# file that exists. verify-action runs the container as the host user, not root, and the
# downloaded policy files are created 0600 before the build shares them, so this probe runs as
# a non-root user (see resolve_providers) and reads each pinned policy file and loads its runner.
assert os.getuid() != 0, "the provider probe must not run as root"
print("running as uid", os.getuid())
for name in ("go1", "t1"):
    shipped = load_robot(name)
    shipped_model = Path(shipped.model().path)
    assert shipped_model.is_file(), shipped_model
    print("resolved", name, type(shipped).__name__, shipped_model.name)
for name, controller in (("g1", g1_controller), ("go1", go1_controller), ("t1", t1_controller)):
    policy_file, policy_sha = controller.pinned(controller.POLICY)
    assert sha256(policy_file) == policy_sha, (name, policy_file)
    policy_runner = controller.runner()
    print("loaded policy runner", name, type(policy_runner).__name__, policy_file.name)
print("resolved mujoco", type(simulator).__name__)
print("resolved mock robot", type(mock_robot).__name__)
print("resolved mock simulator", type(mock_simulator).__name__)

described = robot.model()
model_path = Path(described.path)
assert model_path.is_file(), model_path
assert sha256(model_path) == described.sha256
print("g1 model file", model_path.name)
policy_path, policy_digest = pinned(POLICY)
assert policy_path.is_file(), policy_path
assert sha256(policy_path) == policy_digest
print("g1 policy file", policy_path.name)
pinned_model, model_digest = pinned(MODEL)
assert pinned_model.is_file(), pinned_model
assert sha256(pinned_model) == model_digest
# G1 used a wrapper around the pinned XML before adding rangefinders. Its new
# generated model embeds the pinned robot body tree so it can attach sensor sites.
root = ElementTree.parse(model_path).getroot()
assert root.tag == "mujoco", root.tag
includes = {
    (model_path.parent / item.attrib["file"]).resolve()
    for item in root.findall("include")
}
if model_path.resolve() != pinned_model.resolve() and pinned_model.resolve() not in includes:
    source = ElementTree.parse(pinned_model).getroot()
    for query in ("./worldbody//body", "./worldbody//joint"):
        names = [node.get("name") for node in source.findall(query)]
        assert names, query
        assert [node.get("name") for node in root.findall(query)] == names, query
    assert len(root.findall("./sensor/rangefinder")) >= 3, "missing G1 rangefinders"
# The pinned robot MJCF refers to the world's floor in its foot collision pairs.
# Use the installed simulator's public setup to attach the exact descriptor to
# the real hallway. Setup compiles the scene and validates all named model parts.
assert described.keyframe, "G1 must name the starting keyframe"
hallway = world_bytes("hallway-open", "0.2.0")
simulator.setup({
    "trial": "g1-provider-model",
    "world": {"spec": json.loads(hallway), "sha256": digest_bytes(hallway).hexdigest()},
    "robot": "g1",
    "robot_model": described.to_config(),
})
simulator.stop()
"""


@when("I resolve the g1 robot and the mujoco simulator by entry-point name")
def resolve_providers(consumer):
    # As verify-action does: the host user's uid:gid, not root, read-only and offline.
    invocation = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                  "--network=none", "--read-only", "--tmpfs", "/tmp",
                  "--entrypoint", "python", consumer["image"], "-c", RESOLVE_PROVIDERS]
    result = subprocess.run(invocation, capture_output=True, text=True, timeout=180)
    consumer["result"] = result
    print(f"$ python -c RESOLVE_PROVIDERS\nimage: {consumer['image']}\nexit: {result.returncode}\n"
          f"{result.stdout}{result.stderr}")


# Imports each top-level module every named distribution installs, so a missing or broken
# dependency of any Living Proof library fails here, offline, as a consumer would see it.
IMPORT_DISTRIBUTIONS = """
import importlib, importlib.metadata as metadata, sys
for name in sys.argv[1:]:
    distribution = metadata.distribution(name)
    modules = sorted({path.parts[0].removesuffix('.py') for path in distribution.files or []
                      if path.suffix == '.py' and path.parts[0] != '..'
                      and not path.parts[0].endswith(('.dist-info', '.data'))})
    assert modules, f'{name} installs no modules'
    for module in modules:
        importlib.import_module(module)
    print(f"{name} {distribution.version} imported {' '.join(modules)}")
"""


@when("I import every module of each of these distributions")
def import_distributions(consumer, datatable):
    header, *rows = datatable
    assert header == ["distribution"] and rows
    consumer["distributions"] = [row[0] for row in rows]
    invocation = ["docker", "run", "--rm", "--network=none", "--read-only", "--tmpfs", "/tmp",
                  "--entrypoint", "python", consumer["image"], "-c", IMPORT_DISTRIBUTIONS,
                  *consumer["distributions"]]
    result = subprocess.run(invocation, capture_output=True, text=True, timeout=180)
    consumer["result"] = result
    print(f"$ python -c IMPORT_DISTRIBUTIONS {' '.join(consumer['distributions'])}\n"
          f"image: {consumer['image']}\nexit: {result.returncode}\n{result.stdout}{result.stderr}")


@then("the output reports each of them at its locked version")
def locked_distribution_versions(consumer):
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    reported = {line.split()[0]: line.split()[1] for line in consumer["result"].stdout.splitlines()
                if " imported " in line}
    for name in consumer["distributions"]:
        versions = {p["version"] for p in lock["package"] if p["name"] == name}
        assert len(versions) == 1, f"{name} is not locked once: {versions}"
        assert reported.get(name) == versions.pop(), (name, consumer["result"].stdout)


@then(parsers.parse("the exit status is {expected:d}"))
def exit_status(consumer, expected):
    result = consumer["result"]
    assert result.returncode == expected, result.stdout + result.stderr


@then(parsers.parse('the output contains "{text}"'))
def output_contains(consumer, text):
    result = consumer["result"]
    assert text in result.stdout + result.stderr


@then(parsers.parse("the {mode} reports the locked {plugin} version"))
def plugin_version(consumer, mode, plugin):
    package_name = {
        "Reporter": "livingproof-reporter",
        "Verifier": "livingproof-verifier",
        "Robot": "livingproof-robot",
        "Sim": "livingproof-sim",
    }[plugin]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package, = [p for p in lock["package"] if p["name"] == package_name]
    version = package["version"]
    if mode == "overview":
        assert f"{package_name}: installed ({version})" in consumer["result"].stdout.splitlines()
    elif mode == "named status":
        assert consumer["result"].stdout.strip() == f"{package_name} {version}"
    else:
        raise AssertionError(f"Unsupported mode: {mode}")
