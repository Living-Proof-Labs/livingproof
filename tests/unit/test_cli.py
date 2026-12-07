# SPDX-License-Identifier: Apache-2.0
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner
from livingproof import cli


@pytest.fixture
def entries(monkeypatch):
    entries = []
    monkeypatch.setattr(cli, "entry_points", lambda *, group: entries)
    return entries


def ep(name, value):
    return SimpleNamespace(name=name, load=lambda: value)


def run(*args):
    return CliRunner().invoke(cli.main, args)


def test_empty_startup_and_missing_plugins(entries):
    for args in [(), ("--help",)]:
        result = run(*args)
        assert result.exit_code == 0
        assert "report" in result.output
        assert "verifier" in result.output
    for args in [("report",), ("report", "--help")]:
        result = run(*args)
        assert result.exit_code == 1
        assert "livingproof plugins install livingproof-reporter" in result.output
        assert "same Python environment" in result.output
        assert "No packages are installed automatically" in result.output
    for args in [("verifier",), ("verifier", "--help")]:
        result = run(*args)
        assert result.exit_code == 1
        assert "livingproof plugins install livingproof-verifier" in result.output
        assert "No packages are installed automatically" in result.output
    assert run("unknown").exit_code == 2
    assert run("capability").exit_code == 2


def test_delegates_command_and_error(entries):
    @click.command()
    @click.option("--fail", is_flag=True)
    def report(fail):
        if fail:
            raise click.ClickException("original error")
        click.echo("original report")
    entries.append(ep("report", report))
    assert run("report").output == "original report\n"
    assert run("report", "--help").exit_code == 0
    result = run("report", "--fail")
    assert result.exit_code == 1
    assert "original error" in result.output


def test_help_does_not_import_broken_plugin(entries):
    def broken():
        raise ImportError("missing dependency")
    entries.append(SimpleNamespace(name="report", load=broken))
    assert run("--help").exit_code == 0
    result = run("report")
    assert result.exit_code == 1
    assert "ImportError: missing dependency" in result.output


def test_duplicates_invalid_objects_and_names(entries):
    entries.extend([ep("report", object()), ep("INVALID", object())])
    assert "INVALID" not in run("--help").output
    assert "Click Command" in run("report").output
    entries.append(ep("report", object()))
    assert "Multiple installed plugins" in run("report").output


def test_arbitrary_plugin_and_bash_completion(entries):
    @click.command()
    def inspect():
        click.echo("inspect")
    entries.append(ep("inspect", inspect))
    assert run("inspect").output == "inspect\n"
    result = CliRunner().invoke(cli.main, [], prog_name="livingproof", env={
        "_LIVINGPROOF_COMPLETE": "bash_complete", "COMP_WORDS": "livingproof in",
        "COMP_CWORD": "1"})
    assert result.exit_code == 0
    assert "plain,inspect" in result.output
    assert "plain,install" in result.output


def test_plugin_explicit_exit_code(entries):
    @click.command()
    @click.pass_context
    def report(ctx):
        ctx.exit(7)
    entries.append(ep("report", report))
    assert run("report").exit_code == 7


def test_completion_listing_does_not_import_plugins(entries):
    imports = []

    def forbidden():
        imports.append(True)
        raise AssertionError("listing imported a plugin")
    entries.append(SimpleNamespace(name="inspect", load=forbidden))
    result = CliRunner().invoke(cli.main, [], prog_name="livingproof", env={
        "_LIVINGPROOF_COMPLETE": "bash_complete", "COMP_WORDS": "livingproof ins",
        "COMP_CWORD": "1"})
    assert result.exit_code == 0
    assert "plain,inspect" in result.output
    assert imports == []


def test_nested_completion_never_invokes_callbacks(entries):
    @click.group()
    def report():
        pytest.fail("report callback executed")

    @report.command()
    @click.option("--format", type=click.Choice(["html", "json"]))
    def render(format):
        pytest.fail("render callback executed")

    entries.append(ep("report", report))
    result = CliRunner().invoke(cli.main, [], prog_name="livingproof", env={
        "_LIVINGPROOF_COMPLETE": "bash_complete",
        "COMP_WORDS": "livingproof report render --format h", "COMP_CWORD": "4"})
    assert result.exit_code == 0
    assert result.output == "plain,html\n"

