# SPDX-License-Identifier: Apache-2.0
"""Decisions the reusable system test makes, so a CI wrapper only forwards its inputs."""
from importlib.metadata import PackageNotFoundError, entry_points, version
import json
from pathlib import Path

import click

SIM_GROUP = "livingproof.sims"
VERIFIER = "livingproof-verifier"
# The mock fixture runs three cases; each expects the verdict its evaluator is built to give.
MOCK_CASES = (("pass", "PASS"), ("fail", "FAIL"), ("advisory", "INCONCLUSIVE"))
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")


def plan_cases(sim="mock", expected=""):
    """Return the matrix of cases to run: the three mock cases, or one caller-defined case."""
    if not expected and sim == "mock":
        return {"include": [{"mock": mock, "verdict": verdict} for mock, verdict in MOCK_CASES]}
    if expected not in VERDICTS:
        raise click.ClickException(
            f"A run with simulator {sim!r} needs an expected verdict of "
            f"{', '.join(VERDICTS)}; got {expected!r}"
        )
    return {"include": [{"mock": "pass", "verdict": expected}]}


def require_verifier(expected):
    """Fail unless the installed livingproof-verifier is exactly the version asked for."""
    try:
        installed = version(VERIFIER)
    except PackageNotFoundError:
        raise click.ClickException(f"{VERIFIER} is not installed, the run asked for {expected!r}")
    if installed != expected:
        raise click.ClickException(
            f"Installed {VERIFIER} is {installed!r}, the run asked for {expected!r}"
        )
    return installed


def require_simulator(sim):
    """Fail unless a simulator entry point named sim is installed."""
    names = sorted(entry.name for entry in entry_points(group=SIM_GROUP))
    if sim not in names:
        raise click.ClickException(f"missing {sim} simulator entry point: {names}")


def stage_inputs(root, config="", evaluators=""):
    """Resolve the caller's config and evaluator paths inside the downloaded inputs folder."""
    names = evaluators.split()
    if not config and not names:
        return {"config": "", "evaluators": ""}
    base = Path(root).resolve()
    if not base.is_dir():
        raise click.ClickException(
            "config and evaluators are paths inside the inputs artifact, "
            f"but {root} was not downloaded; pass inputs-artifact"
        )

    def inside(name):
        path = (base / name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(base):
            raise click.ClickException(f"{name!r} must stay inside the inputs artifact")
        if not path.is_file():
            raise click.ClickException(f"{name!r} is not in the inputs artifact")
        return str(path)

    return {
        "config": inside(config) if config else "",
        "evaluators": " ".join(inside(name) for name in names),
    }


@click.group("system-test")
def system_test():
    """Checks the reusable system test runs on its own inputs and on the image under test."""


@system_test.command()
@click.option("--sim", default="mock", show_default=True)
@click.option("--expected", default="", help="Expected verdict: PASS, FAIL or INCONCLUSIVE.")
def plan(sim, expected):
    """Print the case matrix as JSON."""
    click.echo(json.dumps(plan_cases(sim, expected), separators=(",", ":")))


@system_test.command("require-verifier")
@click.option("--expected", required=True, help="Verifier version the image must report.")
def require_verifier_command(expected):
    """Fail unless the installed livingproof-verifier is the expected version."""
    click.echo(require_verifier(expected))


@system_test.command("require-simulator")
@click.option("--sim", required=True)
def require_simulator_command(sim):
    """Fail unless the image provides the simulator."""
    require_simulator(sim)


@system_test.command("stage-inputs")
@click.option("--root", required=True, type=click.Path(), help="Folder the inputs artifact was downloaded to.")
@click.option("--config", default="", help="Config path inside the inputs artifact.")
@click.option("--evaluators", default="", help="Space-separated evaluator descriptor paths inside it.")
def stage_inputs_command(root, config, evaluators):
    """Print config= and evaluators= lines with absolute paths."""
    for key, value in stage_inputs(root, config, evaluators).items():
        click.echo(f"{key}={value}")
