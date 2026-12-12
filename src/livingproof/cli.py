# SPDX-License-Identifier: Apache-2.0
"""Discover installed Click commands without importing plugins during root help."""
from importlib.metadata import PackageNotFoundError, distribution, entry_points
import re

import click
from click.shell_completion import CompletionItem

from .python_install import install
from .completion import completion
from .plugin_management import RECOGNIZED_PLUGINS, inspect_plugin, plugins
from .system_test import system_test

PLUGIN_GROUP = "livingproof.commands"
RECOGNIZED_COMMANDS = {command: package for package, command in RECOGNIZED_PLUGINS.items()}
INSTALL_REPORT = (
    "Install explicitly with: livingproof plugins install livingproof-reporter. "
    "To pin a release, append --version 2.0.0. The installer targets the same Python environment "
    "as livingproof. No packages are installed automatically."
)
INSTALL_VERIFIER = (
    "Install explicitly with: livingproof plugins install livingproof-verifier. "
    "The installer targets the same Python environment as livingproof "
    "and verifies any required common dependency. "
    "No packages are installed automatically."
)
INSTALL_RESULTS = (
    "Install explicitly with: livingproof plugins install livingproof-results. "
    "The installer targets the same Python environment as livingproof. "
    "No packages are installed automatically."
)
INSTALL_RESULTS_GITHUB_ACTIONS = (
    "Install explicitly with: livingproof plugins install "
    "livingproof-results-github-actions. "
    "The installer targets the same Python environment as livingproof. "
    "No packages are installed automatically."
)
INSTALL_ROBOT = (
    "Install explicitly with: livingproof plugins install livingproof-robot. "
    "The installer targets the same Python environment as livingproof. "
    "No packages are installed automatically."
)
INSTALL_SIM = (
    "Install explicitly with: livingproof plugins install livingproof-sim. "
    "The installer targets the same Python environment as livingproof. "
    "No packages are installed automatically."
)


ARCHIVED_REPORTER = "livingproof-capability-report"


def report_guidance():
    try:
        distribution(ARCHIVED_REPORTER)
    except PackageNotFoundError:
        return INSTALL_REPORT
    return (f"An installed archived {ARCHIVED_REPORTER} is ignored; it is no longer read. "
            + INSTALL_REPORT)


class Unavailable(click.Command):
    def __init__(self, name, reason):
        super().__init__(name, help=reason)
        self.reason = reason

    def get_help(self, ctx):
        raise click.ClickException(self.reason)

    def invoke(self, ctx):
        raise click.ClickException(self.reason)


class Plugins(click.Group):
    """One small entry-point contract: names map directly to Click commands on the root CLI."""

    def candidates(self):
        found = {}
        for entry in entry_points(group=PLUGIN_GROUP):
            if re.fullmatch(r"[a-z][a-z0-9-]*", entry.name) and entry.name not in self.commands:
                found.setdefault(entry.name, []).append(entry)
        return found

    def list_commands(self, ctx):
        return sorted({
            *self.commands,
            "report",
            "verifier",
            "results",
            "results-github-actions",
            "robot",
            "sim",
            *self.candidates(),
        })

    def shell_complete(self, ctx, incomplete):
        # Listing plugins must not import them. Click resolves the selected entry
        # through get_command during resilient parsing for deeper completions.
        commands = [] if incomplete.startswith("-") else [
            CompletionItem(name) for name in self.list_commands(ctx)
            if name.startswith(incomplete)
        ]
        return commands + click.Command.shell_complete(self, ctx, incomplete)

    def format_commands(self, ctx, formatter):
        found = self.candidates()
        absent_help = {
            "report": "Optional reporting plugin (install required)",
            "verifier": "Optional verification plugin (install required)",
            "results": "Optional results storage plugin (install required)",
            "results-github-actions": "Optional GitHub Actions results plugin (install required)",
            "robot": "Optional robot contract plugin (install required)",
            "sim": "Optional simulator contract plugin (install required)",
        }
        rows = []
        for name in self.list_commands(ctx):
            if name in self.commands:
                rows.append((name, self.commands[name].get_short_help_str()))
            elif name in found:
                rows.append((name, "Installed plugin"))
            else:
                rows.append((name, absent_help.get(name, "Installed plugin")))
        with formatter.section("Commands"):
            formatter.write_dl(rows)

    def get_command(self, ctx, name):
        if name in self.commands:
            return self.commands[name]
        entries = self.candidates().get(name, [])
        if not entries:
            package = RECOGNIZED_COMMANDS.get(name)
            if package is not None:
                status = inspect_plugin(package)
                if status.state == "unusable":
                    return Unavailable(
                        name,
                        f"Plugin '{name}' is unusable: {status.detail} "
                        f"Inspect with: livingproof plugins status {package}",
                    )
                if status.state == "error":
                    return Unavailable(
                        name,
                        f"Cannot inspect plugin '{name}': {status.detail} "
                        f"Inspect with: livingproof plugins status {package}",
                    )
            if name == "report":
                return Unavailable(name, report_guidance())
            if name == "verifier":
                return Unavailable(name, INSTALL_VERIFIER)
            if name == "results":
                return Unavailable(name, INSTALL_RESULTS)
            if name == "results-github-actions":
                return Unavailable(name, INSTALL_RESULTS_GITHUB_ACTIONS)
            if name == "robot":
                return Unavailable(name, INSTALL_ROBOT)
            if name == "sim":
                return Unavailable(name, INSTALL_SIM)
            return None
        if len(entries) != 1:
            return Unavailable(name, f"Multiple installed plugins provide '{name}'. "
                               "Remove the conflicting distribution from this environment.")
        entry = entries[0]
        try:
            command = entry.load()
            if not isinstance(command, click.Command):
                raise TypeError("entry point must expose a Click Command")
        except Exception as exc:
            return Unavailable(name, f"Cannot load plugin '{name}': {type(exc).__name__}: {exc}")
        return command


def show_version(ctx, param, value):
    if not value or ctx.resilient_parsing:
        return
    from .version import current_version
    identity, package, source = current_version()
    click.echo(f"livingproof, version {identity}")
    click.echo(f"Package: {package}; identity source: {source}")
    ctx.exit()


@click.group(cls=Plugins, invoke_without_command=True)
@click.option("--version", is_flag=True, is_eager=True, expose_value=False,
              callback=show_version, help="Show this tool’s build identity and package version.")
@click.pass_context
def main(ctx):
    """Living Proof Labs: specs, evidence, assessments and portable reports.

    Plugins come from packages explicitly installed in this Python environment.

    \b
    Enable tab completion in this Bash shell:
      eval "$(livingproof completion bash)"
    For installed-file status and new-shell setup:
      livingproof completion status
    """
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


main.add_command(completion)

main.add_command(plugins)

main.add_command(install)

main.add_command(system_test)
