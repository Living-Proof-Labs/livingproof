# SPDX-License-Identifier: Apache-2.0
"""Regression tests for livingproof-reporter registration and report entry point."""

import os
from pathlib import Path
import subprocess
import sys
import zipfile

from click.testing import CliRunner
import pytest

from livingproof import plugin_management as pm
from livingproof.cli import main

ROOT = Path(__file__).resolve().parents[2]


def test_root_only_reporter_guidance_offline(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(pm.metadata, "distribution", absent)
    monkeypatch.setattr("livingproof.cli.entry_points", lambda *, group: [])
    monkeypatch.setattr(pm, "request", lambda url: pytest.fail("unexpected network"))

    runner = CliRunner()
    root_help = runner.invoke(main, ["--help"])
    assert root_help.exit_code == 0
    assert "report" in root_help.output

    report_help = runner.invoke(main, ["report", "--help"])
    assert report_help.exit_code == 1
    assert "livingproof plugins install livingproof-reporter" in report_help.output
    assert "No packages are installed automatically" in report_help.output

    status = runner.invoke(main, ["plugins", "status", pm.REPORTER])
    assert status.exit_code == 1
    assert "not installed" in status.output


def _write_reporter_wheel(wheel_path: Path, version: str = "1.1.0",
                          name: str = "livingproof-reporter",
                          group: str = "livingproof.commands") -> Path:
    package = name.replace("-", "_")
    dist_info = f"{package}-{version}.dist-info"
    with zipfile.ZipFile(wheel_path, "w") as archive:
        archive.writestr(
            f"{package}/__init__.py",
            f'__version__ = "{version}"\n',
        )
        archive.writestr(
            f"{package}/cli.py",
            (
                "import click\n"
                '@click.group(name="report")\n'
                "def report():\n"
                '    """Serve interactive verification report viewers."""\n'
                '@report.command("serve")\n'
                '@click.option("--results-dir", required=True)\n'
                "def serve_command(results_dir):\n"
                '    """Serve results from RESULTS_DIR."""\n'
                "    click.echo(results_dir)\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/METADATA",
            (
                "Metadata-Version: 2.1\n"
                f"Name: {name}\n"
                f"Version: {version}\n"
                "Requires-Dist: click>=8.1\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/entry_points.txt",
            f"[{group}]\nreport = {package}.cli:report\n",
        )
        archive.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test-fixture\nRoot-IsPurelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(f"{dist_info}/RECORD", "")
    return wheel_path


def _install_wheel(wheel_path: Path, site: Path) -> None:
    from installer import install
    from installer.destinations import SchemeDictionaryDestination
    from installer.sources import WheelFile

    destination = SchemeDictionaryDestination(
        {"purelib": str(site), "platlib": str(site), "headers": str(site / "include"),
         "scripts": str(site / "bin"), "data": str(site / "data")},
        interpreter=sys.executable,
        script_kind="posix",
    )
    with WheelFile.open(wheel_path) as source:
        install(source=source, destination=destination, additional_metadata={})


def _cli_runner(site: Path):
    env = {
        **os.environ,
        "PYTHONPATH": f"{site}{os.pathsep}{os.pathsep.join(sys.path)}",
    }

    def run_cli(*args):
        return subprocess.run(
            [sys.executable, "-c", "from livingproof.cli import main; main()", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    return run_cli


def test_switch_from_capability_report_to_reporter(tmp_path):
    site = tmp_path / "site"
    # The archived provider registered `report` in the old entry point group.
    _install_wheel(_write_reporter_wheel(
        tmp_path / "livingproof_capability_report-5.0.12-py3-none-any.whl",
        version="5.0.12", name="livingproof-capability-report",
        group="livingproof.capability.commands"), site)
    run_cli = _cli_runner(site)

    old_only = run_cli("report", "--help")
    assert old_only.returncode == 1
    assert "livingproof plugins install livingproof-reporter" in old_only.stderr
    assert "archived livingproof-capability-report is ignored" in old_only.stderr

    _install_wheel(_write_reporter_wheel(
        tmp_path / "livingproof_reporter-1.1.0-py3-none-any.whl"), site)
    switched = run_cli("report", "--help")
    assert switched.returncode == 0, switched.stdout + switched.stderr
    assert "serve" in switched.stdout
    status = run_cli("plugins", "status")
    assert status.returncode == 0, status.stdout + status.stderr
    assert "livingproof-reporter: installed (1.1.0)" in status.stdout


def test_installed_reporter_wheel_discovers_report_and_status(tmp_path):
    site = tmp_path / "site"
    _install_wheel(_write_reporter_wheel(
        tmp_path / "livingproof_reporter-1.1.0-py3-none-any.whl"), site)
    run_cli = _cli_runner(site)

    help_proc = run_cli("report", "--help")
    assert help_proc.returncode == 0, help_proc.stdout + help_proc.stderr
    assert "serve" in help_proc.stdout

    serve_help = run_cli("report", "serve", "--help")
    assert serve_help.returncode == 0, serve_help.stdout + serve_help.stderr
    assert "--results-dir" in serve_help.stdout

    status_named = run_cli("plugins", "status", "livingproof-reporter")
    assert status_named.returncode == 0, status_named.stdout + status_named.stderr
    assert status_named.stdout.strip() == "livingproof-reporter 1.1.0"

    status_all = run_cli("plugins", "status")
    assert status_all.returncode == 0, status_all.stdout + status_all.stderr
    assert "livingproof-reporter: installed (1.1.0)" in status_all.stdout
