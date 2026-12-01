# SPDX-License-Identifier: Apache-2.0
"""Test-only plugin: no Reporter, Common dependency or production registration."""
from importlib.metadata import version
import click


@click.command()
@click.option('--mode', type=click.Choice(['alpha', 'beta']), default='alpha')
@click.option('--input', 'input_path', type=click.Path(exists=True))
@click.option('--output', type=click.Path())
def command(mode, input_path, output):
    click.echo(f'{version("livingproof-test-plugin")} {mode}')
