# SPDX-License-Identifier: Apache-2.0
"""Regression tests for livingproof-robot and livingproof-sim registration."""

import os
from pathlib import Path
import socket
import subprocess
import sys
import zipfile

from click.testing import CliRunner
import pytest

from livingproof import plugin_management as pm
from livingproof.cli import main

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_VERSION = "0.0.4"


def _block_outbound_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected network")

    monkeypatch.setattr(pm, "request", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def test_robot_and_sim_plugins_are_registered_in_plugin_management():
    assert pm.ROBOT == "livingproof-robot"
    assert pm.REGISTRY[pm.ROBOT] == "Living-Proof-Labs/livingproof-robot"
    assert pm.RECOGNIZED_PLUGINS[pm.ROBOT] == "robot"

    assert pm.SIM == "livingproof-sim"
    assert pm.REGISTRY[pm.SIM] == "Living-Proof-Labs/livingproof-sim"
    assert pm.RECOGNIZED_PLUGINS[pm.SIM] == "sim"


def test_root_only_robot_and_sim_guidance_offline(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(pm.metadata, "distribution", absent)
    monkeypatch.setattr("livingproof.cli.entry_points", lambda *, group: [])
    _block_outbound_network(monkeypatch)

    runner = CliRunner()
    root_help = runner.invoke(main, ["--help"])
    assert root_help.exit_code == 0
    assert "robot" in root_help.output
    assert "sim" in root_help.output

    for cmd, pkg in (
        ("robot", pm.ROBOT),
        ("sim", pm.SIM),
    ):
        help_res = runner.invoke(main, [cmd, "--help"])
        assert help_res.exit_code == 1
        assert f"Install explicitly with: livingproof plugins install {pkg}." in help_res.output
        assert "No packages are installed automatically" in help_res.output

        status = runner.invoke(main, ["plugins", "status", pkg])
        assert status.exit_code == 1
        assert "not installed" in status.output


def _write_plugin_wheel(
    wheel_path: Path,
    dist_name: str,
    pkg_name: str,
    entry_name: str,
    subcommand: str,
    option: str,
    version: str = FIXTURE_VERSION,
) -> Path:
    dist_info = f"{pkg_name}-{version}.dist-info"
    with zipfile.ZipFile(wheel_path, "w") as archive:
        archive.writestr(f"{pkg_name}/__init__.py", f'__version__ = "{version}"\n')
        archive.writestr(
            f"{pkg_name}/cli.py",
            (
                "import click\n"
                f'@click.group(name="{entry_name}")\n'
                "def cmd():\n"
                '    """Test fixture plugin."""\n'
                f'@cmd.command("{subcommand}")\n'
                f'@click.option("{option}", required=True)\n'
                "def sub(**kwargs):\n"
                "    click.echo(str(kwargs))\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/METADATA",
            (
                "Metadata-Version: 2.1\n"
                f"Name: {dist_name}\n"
                f"Version: {version}\n"
                "Requires-Dist: click>=8.1\n"
            ),
        )
        archive.writestr(
            f"{dist_info}/entry_points.txt",
            f"[livingproof.commands]\n{entry_name} = {pkg_name}.cli:cmd\n",
        )
        archive.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test-fixture\nRoot-IsPurelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(f"{dist_info}/RECORD", "")
    return wheel_path


def test_installed_robot_and_sim_wheels_discover_commands_and_status(tmp_path):
    from installer import install
    from installer.destinations import SchemeDictionaryDestination
    from installer.sources import WheelFile

    site = tmp_path / "site"
    destination = SchemeDictionaryDestination(
        {"purelib": str(site), "platlib": str(site), "headers": str(site / "include"),
         "scripts": str(site / "bin"), "data": str(site / "data")},
        interpreter=sys.executable,
        script_kind="posix",
    )

    for wheel_path in (
        _write_plugin_wheel(
            tmp_path / f"livingproof_robot-{FIXTURE_VERSION}-py3-none-any.whl",
            "livingproof-robot",
            "livingproof_robot",
            "robot",
            "probe-fake",
            "--sample",
        ),
        _write_plugin_wheel(
            tmp_path / f"livingproof_sim-{FIXTURE_VERSION}-py3-none-any.whl",
            "livingproof-sim",
            "livingproof_sim",
            "sim",
            "probe-fake",
            "--trial",
        ),
    ):
        with WheelFile.open(wheel_path) as source:
            install(source=source, destination=destination, additional_metadata={})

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

    for entry_name, subcommand, option, dist_name in (
        ("robot", "probe-fake", "--sample", "livingproof-robot"),
        ("sim", "probe-fake", "--trial", "livingproof-sim"),
    ):
        help_proc = run_cli(entry_name, "--help")
        assert help_proc.returncode == 0, help_proc.stdout + help_proc.stderr
        assert subcommand in help_proc.stdout

        sub_help = run_cli(entry_name, subcommand, "--help")
        assert sub_help.returncode == 0, sub_help.stdout + sub_help.stderr
        assert option in sub_help.stdout

        status_named = run_cli("plugins", "status", dist_name)
        assert status_named.returncode == 0, status_named.stdout + status_named.stderr
        assert status_named.stdout.strip() == f"{dist_name} {FIXTURE_VERSION}"
