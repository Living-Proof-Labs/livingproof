# SPDX-License-Identifier: Apache-2.0
"""Regression tests for livingproof-verifier registration and verifier entry point."""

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


def test_verifier_is_registered_in_plugin_management():
    assert pm.VERIFIER == "livingproof-verifier"
    assert pm.REGISTRY[pm.VERIFIER] == (
        "Living-Proof-Labs/livingproof-verifier",
        "livingproof-verifier",
    )
    assert pm.RECOGNIZED_PLUGINS[pm.VERIFIER] == "verifier"


def test_root_only_verifier_guidance_offline(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(pm.metadata, "distribution", absent)
    monkeypatch.setattr("livingproof.cli.entry_points", lambda *, group: [])
    monkeypatch.setattr(pm, "request", lambda url: pytest.fail("unexpected network"))

    runner = CliRunner()
    root_help = runner.invoke(main, ["--help"])
    assert root_help.exit_code == 0
    assert "verifier" in root_help.output
    assert "capability" not in root_help.output

    verifier_help = runner.invoke(main, ["verifier", "--help"])
    assert verifier_help.exit_code == 1
    assert "livingproof plugins install livingproof-verifier" in verifier_help.output
    assert "No packages are installed automatically" in verifier_help.output

    status = runner.invoke(main, ["plugins", "status", pm.VERIFIER])
    assert status.exit_code == 1
    assert "not installed" in status.output


def _write_verifier_wheel(wheel_path: Path, version: str = "1.0.0") -> Path:
    dist_info = f"livingproof_verifier-{version}.dist-info"
    with zipfile.ZipFile(wheel_path, "w") as archive:
        archive.writestr(
            "livingproof_verifier/__init__.py",
            f'__version__ = "{version}"\n',
        )
        archive.writestr(
            "livingproof_verifier/cli.py",
            (
                "import click\n"
                '@click.group(name="verifier")\n'
                "def verify():\n"
                '    """Run configured robot trials and write versioned verification results."""\n'
                '@verify.command("run")\n'
                '@click.option("--config", required=True)\n'
                '@click.option("--output", required=True)\n'
                "def run_command(config, output):\n"
                '    """Run the configured trial."""\n'
                "    click.echo(f'{config} -> {output}')\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/METADATA",
            (
                "Metadata-Version: 2.1\n"
                "Name: livingproof-verifier\n"
                f"Version: {version}\n"
                "Requires-Dist: click>=8.1\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/entry_points.txt",
            "[livingproof.capability.commands]\nverifier = livingproof_verifier.cli:verify\n",
        )
        archive.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test-fixture\nRoot-IsPurelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(f"{dist_info}/RECORD", "")
    return wheel_path


def test_installed_verifier_wheel_discovers_verifier_and_status(tmp_path):
    from installer import install
    from installer.destinations import SchemeDictionaryDestination
    from installer.sources import WheelFile

    wheel_path = _write_verifier_wheel(tmp_path / "livingproof_verifier-1.0.0-py3-none-any.whl")
    site = tmp_path / "site"
    destination = SchemeDictionaryDestination(
        {"purelib": str(site), "platlib": str(site), "headers": str(site / "include"),
         "scripts": str(site / "bin"), "data": str(site / "data")},
        interpreter=sys.executable,
        script_kind="posix",
    )
    with WheelFile.open(wheel_path) as source:
        install(source=source, destination=destination, additional_metadata={})

    env = {
        **os.environ,
        "PYTHONPATH": f"{site}{os.pathsep}{os.pathsep.join(sys.path)}",
    }

    def run_cli(*args):
        proc = subprocess.run(
            [sys.executable, "-c", "from livingproof.cli import main; main()", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc

    help_proc = run_cli("verifier", "--help")
    assert help_proc.returncode == 0, help_proc.stdout + help_proc.stderr
    assert "run" in help_proc.stdout

    run_help = run_cli("verifier", "run", "--help")
    assert run_help.returncode == 0, run_help.stdout + run_help.stderr
    assert "--config" in run_help.stdout
    assert "--output" in run_help.stdout

    status_named = run_cli("plugins", "status", "livingproof-verifier")
    assert status_named.returncode == 0, status_named.stdout + status_named.stderr
    assert status_named.stdout.strip() == "livingproof-verifier 1.0.0"

    status_all = run_cli("plugins", "status")
    assert status_all.returncode == 0, status_all.stdout + status_all.stderr
    assert "livingproof-verifier: installed (1.0.0)" in status_all.stdout
