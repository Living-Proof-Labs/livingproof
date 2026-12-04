# SPDX-License-Identifier: Apache-2.0
"""Opt-in canonical-PyPI checks in a disposable venv, never the test interpreter."""
import base64
import hashlib
import os
import subprocess
import venv
import zipfile

import pytest


@pytest.mark.skipif(not os.environ.get('LIVINGPROOF_INSTALL_WHEEL'),
                    reason='set LIVINGPROOF_INSTALL_WHEEL to a candidate wheel; uses public PyPI')
def test_same_version_requires_real_pypi_wheel(tmp_path):
    venv.create(tmp_path / 'env', with_pip=True)
    binary = tmp_path / 'env' / ('Scripts' if os.name == 'nt' else 'bin')
    python = binary / 'python'
    cli = binary / 'livingproof'
    def run(*args, success=True):
        result = subprocess.run([str(a) for a in args], cwd=tmp_path,
                                capture_output=True, text=True)
        assert (result.returncode == 0) == success, result.stdout + result.stderr
        return result.stdout + result.stderr
    run(python, '-m', 'pip', 'install', os.environ['LIVINGPROOF_INSTALL_WHEEL'])
    # A real installed candidate labelled 0.0.0 is not a published PyPI release.
    assert run(python, '-c', 'import importlib.metadata as m; print(m.version("livingproof"))').strip() == '0.0.0'
    before = run(python, '-m', 'pip', 'freeze')
    run(cli, 'install', 'livingproof', '--version', '0.0.0', success=False)
    assert run(python, '-m', 'pip', 'freeze') == before

    # Benign local wheel with a genuine published version but different contents.
    info = 'more_itertools-10.8.0.dist-info'
    files = {
        'more_itertools/__init__.py': b'LOCAL_FIXTURE = True\n',
        f'{info}/METADATA': b'Metadata-Version: 2.1\nName: more-itertools\nVersion: 10.8.0\nRequires-Dist: local-only-unpublished-fixture==0.0.0\n',
        f'{info}/WHEEL': b'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    record = ''.join(f'{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")},{len(data)}\n'
                     for name, data in files.items())
    files[f'{info}/RECORD'] = (record + f'{info}/RECORD,,\n').encode()
    wheel = tmp_path / 'more_itertools-10.8.0-py3-none-any.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    run(python, '-m', 'pip', 'install', '--no-deps', wheel)
    run(python, '-c', 'import more_itertools as m; assert m.LOCAL_FIXTURE')
    before = run(python, '-m', 'pip', 'freeze')
    run(cli, 'install', 'more-itertools', '--version', '10.8.0')
    run(python, '-c', 'import more_itertools as m; assert not hasattr(m, "LOCAL_FIXTURE"); assert list(m.chunked([1,2,3],2)) == [[1,2],[3]]')
    # Direct-url provenance of the deliberately replaced target changes; retained
    # distributions must keep exactly the same versions and origins.
    def retained(text):
        return [line for line in text.splitlines() if not line.startswith('more-itertools')]
    assert retained(run(python, '-m', 'pip', 'freeze')) == retained(before)
