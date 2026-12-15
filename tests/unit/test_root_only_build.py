# SPDX-License-Identifier: Apache-2.0
"""Standard build and release paths never acquire or bake an optional Reporter."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_root_image_python_install_is_uv_only():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    assert ' AS reporting' not in dockerfile
    runtime = dockerfile.split('FROM python-base AS runtime', 1)[1]
    assert 'uv pip install --offline --no-cache' in runtime
    assert '--no-index --find-links=/tmp/wheels' in runtime
    assert '/bin/pip install' not in runtime
    assert 'REPORTER' not in runtime
    assert 'python -m venv /opt/livingproof' in runtime


def test_standard_workflows_use_neutral_fixture_and_keep_publication_gates():
    for name in ('packages.yml', 'verify.yml'):
        workflow = (ROOT / '.github/workflows' / name).read_text()
        assert 'tools/fetch_reporter.py' not in workflow
        assert 'tools/build_test_plugin.py' not in workflow
    stage = (ROOT / 'tools/distributions.py').read_text()
    assert 'fetch_reporter' not in stage and 'artifacts/reporter' not in stage
    assert 'shutil.rmtree(wheels' in stage  # No stale optional wheelhouse contents.
    assert 'stage_locked_runtime_wheels(lock' in stage


def test_runtime_stage_bind_mounts_wheels_without_copying_them():
    dockerfile = (ROOT / 'Dockerfile').read_text()
    runtime = dockerfile.split('FROM python-base AS runtime', 1)[1].split('\nFROM ', 1)[0]
    assert 'COPY dist/wheels' not in runtime
    assert '--mount=type=bind,source=dist/wheels,target=/tmp/wheels' in runtime
