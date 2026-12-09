#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Require that a verifier run used the expected simulator.

``check_sim_run.py RUN_JSON [--name mock]`` reads a saved ``run.json`` and exits non-zero
unless ``provenance.simulator.name`` is the expected name and the run records an
``observation`` artifact whose path ends in ``sim-observations.mcap``. That file has to
exist next to ``run.json``. On success it prints the recorded simulator as one Markdown
list line, for the job summary. The integration cells in verify.yml and
published-image.yml both call it (#294).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SIM_OBSERVATION = "sim-observations.mcap"


class SimCheckError(Exception):
    """The run does not show the expected simulator."""


def check(run_json: Path, expected: str = "mock") -> dict:
    """Return ``provenance.simulator`` after the checks, or raise ``SimCheckError``."""
    try:
        run = json.loads(run_json.read_text())
    except (OSError, ValueError) as error:
        raise SimCheckError(f"cannot read {run_json}: {error}") from error
    provenance = run.get("provenance") if isinstance(run, dict) else None
    simulator = provenance.get("simulator") if isinstance(provenance, dict) else None
    if not isinstance(simulator, dict):
        raise SimCheckError("run.json has no provenance.simulator")
    if simulator.get("name") != expected:
        raise SimCheckError(
            f"provenance.simulator.name is {simulator.get('name')!r}, expected {expected!r}"
        )
    artifacts = run.get("artifacts")
    found = [
        item for item in (artifacts if isinstance(artifacts, list) else [])
        if isinstance(item, dict)
        and item.get("role") == "observation"
        and isinstance(item.get("path"), str)
        and item["path"].endswith(SIM_OBSERVATION)
    ]
    if not found:
        raise SimCheckError(f"run.json has no observation artifact ending in {SIM_OBSERVATION}")
    for item in found:
        if not (run_json.parent / item["path"]).is_file():
            raise SimCheckError(f"observation artifact {item['path']} is not on disk")
    return simulator


def summary_line(simulator: dict) -> str:
    return (
        f"- Simulator: `{simulator.get('name')}`, {simulator.get('distribution')} "
        f"{simulator.get('version')}, entry point `{simulator.get('entry_point')}`"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_json", type=Path)
    parser.add_argument("--name", default="mock", help="expected simulator name")
    args = parser.parse_args(argv)
    try:
        simulator = check(args.run_json, args.name)
    except SimCheckError as error:
        print(f"Simulator check failed: {error}", file=sys.stderr)
        return 1
    print(summary_line(simulator))
    return 0


if __name__ == "__main__":
    sys.exit(main())
