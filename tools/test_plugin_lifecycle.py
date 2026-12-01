# SPDX-License-Identifier: Apache-2.0
"""Run only inside a disposable installed-root environment; no source imports."""
import os
from pathlib import Path
import subprocess
import sys


def run(*args, expected=0, env=None):
    result = subprocess.run(args, text=True, capture_output=True, env=env)
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result.stdout + result.stderr


def check(mode, directory):
    assert mode in ('wheel', 'deb')
    directory = Path(directory)
    root_identity = run('livingproof', '--version')
    assert 'fixture' not in run('livingproof', 'capability', '--help')
    for version in ('1.0.0', '2.0.0', '1.0.0'):
        if mode == 'wheel':
            run(sys.executable, '-m', 'pip', 'install', '--no-index', '--no-deps',
                str(directory / f'livingproof_test_plugin-{version}-py3-none-any.whl'))
        else:
            run('apt-get', 'install', '--yes', '--allow-downgrades',
                str(directory / f'python3-livingproof-test-plugin_{version}_all.deb'))
        assert 'fixture' in run('livingproof', 'capability', '--help')
        assert run('livingproof', 'capability', 'fixture', '--mode', 'beta').strip() == f'{version} beta'
        for words, index, expected in [('livingproof capability fi', '2', 'plain,fixture'),
                                       ('livingproof capability fixture --mode a', '4', 'plain,alpha')]:
            output = run('livingproof', env={**os.environ, '_LIVINGPROOF_COMPLETE': 'bash_complete',
                                            'COMP_WORDS': words, 'COMP_CWORD': index})
            assert expected in output, output
        assert run('livingproof', '--version') == root_identity
        print(f'PASS {mode}: install/discovery/completion {version}', flush=True)
    if mode == 'wheel':
        run(sys.executable, '-m', 'pip', 'uninstall', '-y', 'livingproof-test-plugin')
    else:
        run('apt-get', 'remove', '--yes', 'python3-livingproof-test-plugin')
    assert 'fixture' not in run('livingproof', 'capability', '--help')
    run('livingproof', 'capability', 'fixture', expected=2)
    assert run('livingproof', '--version') == root_identity
    # This fixture deliberately does not claim support by the release installer.
    run('livingproof', 'plugins', 'install', 'livingproof-test-plugin', expected=2)
    print(f'PASS {mode}: removal; unregistered release installer refuses', flush=True)


if __name__ == '__main__':
    check(*sys.argv[1:])
