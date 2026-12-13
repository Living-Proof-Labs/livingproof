# SPDX-License-Identifier: Apache-2.0
"""A failed-jobs rerun finds the candidate artifact the first attempt uploaded (run 49086994245)."""
import fnmatch
import importlib.util
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('run_artifacts', ROOT / 'tools/run_artifacts.py')
ARTIFACTS = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ARTIFACTS
spec.loader.exec_module(ARTIFACTS)

PREFIX = 'verifier-candidate-dist'
RUN = '49086994245'


def _output_name(tmp_path, attempt, run_id=RUN):
    output = tmp_path / f'output-{run_id}-{attempt}'
    environ = {'GITHUB_RUN_ID': run_id, 'GITHUB_RUN_ATTEMPT': attempt, 'GITHUB_OUTPUT': str(output)}
    assert ARTIFACTS.main([PREFIX], environ) == 0
    lines = output.read_text().splitlines()
    assert len(lines) == 1 and lines[0].startswith('name=')
    return lines[0].removeprefix('name=')


def test_rerun_attempt_names_the_artifact_the_first_attempt_uploaded(tmp_path):
    uploaded = _output_name(tmp_path, '1')
    assert _output_name(tmp_path, '2') == uploaded
    assert _output_name(tmp_path, '3') == uploaded


def test_different_runs_do_not_share_an_artifact(tmp_path):
    assert _output_name(tmp_path, '1') != _output_name(tmp_path, '1', run_id='49086994246')


@pytest.mark.parametrize('prefix,run_id', [('', RUN), (PREFIX, ''), (PREFIX, '  ')])
def test_missing_prefix_or_run_id_is_refused(prefix, run_id):
    with pytest.raises(ValueError):
        ARTIFACTS.run_artifact(prefix, run_id)


def _output(tmp_path, prefix, attempt, key=None):
    output = tmp_path / f'output-{prefix}-{attempt}-{key}'
    argv = [prefix, *(['--key', key] if key else [])]
    environ = {'GITHUB_RUN_ID': RUN, 'GITHUB_RUN_ATTEMPT': attempt, 'GITHUB_OUTPUT': str(output)}
    assert ARTIFACTS.main(argv, environ) == 0
    return dict(line.split('=', 1) for line in output.read_text().splitlines())


def test_publish_rerun_reads_the_debian_candidate_and_proofs_attempt_one_uploaded(tmp_path):
    # debian-build and debian-proof passed in attempt 1; a failed-jobs rerun reruns only publish.
    candidate = _output(tmp_path, 'debian-candidate-12.3.4', '1')['name']
    proofs = [_output(tmp_path, 'debian-tested-12.3.4', '1')['name'] + f'-{arch}'
              for arch in ('amd64', 'arm64')]
    publish = {**_output(tmp_path, 'debian-candidate-12.3.4', '2', 'candidate'),
               **_output(tmp_path, 'debian-tested-12.3.4', '2', 'tested')}
    assert publish['candidate'] == candidate
    assert [p for p in proofs if fnmatch.fnmatchcase(p, publish['tested'] + '-*')] == proofs
    other = _output(tmp_path, 'debian-tested-12.3.5', '1')['name'] + '-amd64'
    assert not fnmatch.fnmatchcase(other, publish['tested'] + '-*')


def test_key_selects_the_output_name(tmp_path):
    assert set(_output(tmp_path, PREFIX, '1', 'candidate')) == {'candidate'}
    assert set(_output(tmp_path, PREFIX, '1')) == {'name'}
