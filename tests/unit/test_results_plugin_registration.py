# SPDX-License-Identifier: Apache-2.0
"""Regression tests for livingproof-results and livingproof-results-github-actions registration."""

import os
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
import urllib.request
import zipfile

from click.testing import CliRunner
import pytest

from livingproof import plugin_management as pm
from livingproof.cli import main

ROOT = Path(__file__).resolve().parents[2]


def _block_outbound_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected network")

    monkeypatch.setattr(pm, "request", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def test_offline_network_guard_blocks_socket_and_urllib(monkeypatch):
    _block_outbound_network(monkeypatch)
    with pytest.raises(pytest.fail.Exception, match="unexpected network"):
        urllib.request.urlopen("https://example.invalid/releases")
    with pytest.raises(pytest.fail.Exception, match="unexpected network"):
        socket.create_connection(("example.invalid", 443))


def test_results_plugins_are_registered_in_plugin_management():
    assert pm.RESULTS == "livingproof-results"
    assert pm.REGISTRY[pm.RESULTS] == "Living-Proof-Labs/livingproof-results"
    assert pm.RECOGNIZED_PLUGINS[pm.RESULTS] == "results"

    assert pm.RESULTS_GITHUB_ACTIONS == "livingproof-results-github-actions"
    assert pm.REGISTRY[pm.RESULTS_GITHUB_ACTIONS] == (
        "Living-Proof-Labs/livingproof-results-github-actions"
    )
    assert pm.RECOGNIZED_PLUGINS[pm.RESULTS_GITHUB_ACTIONS] == "results-github-actions"


def test_root_only_results_guidance_offline(monkeypatch):
    def absent(name):
        raise pm.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(pm.metadata, "distribution", absent)
    monkeypatch.setattr("livingproof.cli.entry_points", lambda *, group: [])
    _block_outbound_network(monkeypatch)

    runner = CliRunner()
    root_help = runner.invoke(main, ["--help"])
    assert root_help.exit_code == 0
    assert "results" in root_help.output
    assert "results-github-actions" in root_help.output

    for cmd, pkg in (
        ("results", pm.RESULTS),
        ("results-github-actions", pm.RESULTS_GITHUB_ACTIONS),
    ):
        help_res = runner.invoke(main, [cmd, "--help"])
        assert help_res.exit_code == 1
        assert f"Install explicitly with: livingproof plugins install {pkg}." in help_res.output
        assert "No packages are installed automatically" in help_res.output

        status = runner.invoke(main, ["plugins", "status", pkg])
        assert status.exit_code == 1
        assert "not installed" in status.output


def test_unusable_recognized_plugin_help_reports_unusable_state(monkeypatch):
    _block_outbound_network(monkeypatch)
    monkeypatch.setattr("livingproof.cli.entry_points", lambda *, group: [])
    monkeypatch.setattr(pm.metadata, "entry_points", lambda *, group: [])
    monkeypatch.setattr(
        pm.metadata,
        "distribution",
        lambda name: SimpleNamespace(version="1.1.0", name=name),
    )

    runner = CliRunner()
    for pkg, cmd in pm.RECOGNIZED_PLUGINS.items():
        for args in ([cmd, "--help"], [cmd]):
            res = runner.invoke(main, args)
            assert res.exit_code == 1
            assert "unusable" in res.output
            assert f"{pkg} (1.1.0)" in res.output
            assert f"{cmd} entry point is missing or ambiguous" in res.output
            assert f"livingproof plugins status {pkg}" in res.output
            assert "Install explicitly with:" not in res.output


def _write_plugin_wheel(
    wheel_path: Path,
    dist_name: str,
    pkg_name: str,
    entry_name: str,
    subcommand: str,
    option: str,
    version: str = "1.1.0",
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


def test_installed_results_wheels_discover_commands_and_status(tmp_path):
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
            tmp_path / "livingproof_results-1.1.0-py3-none-any.whl",
            "livingproof-results",
            "livingproof_results",
            "results",
            "list",
            "--store",
        ),
        _write_plugin_wheel(
            tmp_path / "livingproof_results_github_actions-1.1.0-py3-none-any.whl",
            "livingproof-results-github-actions",
            "livingproof_results_github_actions",
            "results-github-actions",
            "load",
            "--output",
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
        ("results", "list", "--store", "livingproof-results"),
        ("results-github-actions", "load", "--output", "livingproof-results-github-actions"),
    ):
        help_proc = run_cli(entry_name, "--help")
        assert help_proc.returncode == 0, help_proc.stdout + help_proc.stderr
        assert subcommand in help_proc.stdout

        sub_help = run_cli(entry_name, subcommand, "--help")
        assert sub_help.returncode == 0, sub_help.stdout + sub_help.stderr
        assert option in sub_help.stdout

        status_named = run_cli("plugins", "status", dist_name)
        assert status_named.returncode == 0, status_named.stdout + status_named.stderr
        assert status_named.stdout.strip() == f"{dist_name} 1.1.0"
