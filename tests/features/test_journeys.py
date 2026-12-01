# SPDX-License-Identifier: Apache-2.0
"""Black-box scenarios: only release fixture data is mounted into fresh consumers."""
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


@then(parsers.parse("the exit status is {expected:d}"))
def exit_status(consumer, expected):
    result = consumer["result"]
    assert result.returncode == expected, result.stdout + result.stderr


@then(parsers.parse('the output contains "{text}"'))
def output_contains(consumer, text):
    result = consumer["result"]
    assert text in result.stdout + result.stderr


@then(parsers.parse("the {mode} reports the locked Reporter version"))
def reporter_version(consumer, mode):
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package, = [p for p in lock["package"] if p["name"] == "livingproof-capability-report"]
    version = package["version"]
    expected = {
        "overview": f"livingproof-capability-report: installed ({version})",
        "named status": f"livingproof-capability-report {version}",
    }[mode]
    assert consumer["result"].stdout.strip() == expected
