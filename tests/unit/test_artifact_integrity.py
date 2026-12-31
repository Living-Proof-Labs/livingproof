# SPDX-License-Identifier: Apache-2.0
"""A partly extracted artifact is refused, not skipped (release run 49141119053, v14.1.2)."""
import hashlib
import importlib.util
from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('artifact_integrity', ROOT / 'tools/artifact_integrity.py')
INTEGRITY = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = INTEGRITY
spec.loader.exec_module(INTEGRITY)

FILES = {
    'development-image-amd64.tar': b'development image bytes' * 1000,
    'image-amd64.tar': b'runtime image bytes' * 1000,
    'livingproof-1.0.0-py3-none-any.whl': b'wheel bytes',
}


def artifact(tmp_path, files=FILES, listed=FILES):
    """Write `files` and a checksum list for `listed`, as the build job uploads them."""
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / 'SHA256SUMS-amd64').write_text(''.join(
        f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in listed.items()))
    return tmp_path


def test_complete_artifact_verifies_every_listed_file(tmp_path):
    assert INTEGRITY.verify_artifact(artifact(tmp_path), 'SHA256SUMS-amd64') == list(FILES)
    assert INTEGRITY.main([str(tmp_path), 'SHA256SUMS-amd64']) == 0


def test_truncated_file_and_files_never_extracted_are_both_reported(tmp_path):
    # What run 49141119053 downloaded: the list, the development image cut short, nothing after it.
    partial = {'development-image-amd64.tar': FILES['development-image-amd64.tar'][:1234]}
    artifact(tmp_path, files=partial, listed=FILES)
    with pytest.raises(INTEGRITY.IncompleteArtifact) as raised:
        INTEGRITY.verify_artifact(tmp_path, 'SHA256SUMS-amd64')
    assert raised.value.mismatched == ('development-image-amd64.tar',)
    assert raised.value.missing == ('image-amd64.tar', 'livingproof-1.0.0-py3-none-any.whl')
    assert INTEGRITY.main([str(tmp_path), 'SHA256SUMS-amd64']) == 1


def test_missing_file_alone_fails_where_sha256sum_ignore_missing_would_pass(tmp_path):
    only_one_present = {'image-amd64.tar': FILES['image-amd64.tar']}
    artifact(tmp_path, files=only_one_present, listed=FILES)
    with pytest.raises(INTEGRITY.IncompleteArtifact) as raised:
        INTEGRITY.verify_artifact(tmp_path, 'SHA256SUMS-amd64')
    assert raised.value.mismatched == ()
    assert raised.value.missing == ('development-image-amd64.tar', 'livingproof-1.0.0-py3-none-any.whl')


def test_unlisted_extra_files_are_not_a_failure(tmp_path):
    artifact(tmp_path)
    (tmp_path / 'compatibility-amd64.json').write_text('{}')
    assert INTEGRITY.main([str(tmp_path), 'SHA256SUMS-amd64']) == 0


@pytest.mark.parametrize('content', ['', '\n', 'not a checksum line\n', 'abc  image-amd64.tar\n'])
def test_unusable_checksum_list_is_refused(tmp_path, content):
    (tmp_path / 'SHA256SUMS-amd64').write_text(content)
    with pytest.raises(ValueError):
        INTEGRITY.parse_checksums(content)
    assert INTEGRITY.main([str(tmp_path), 'SHA256SUMS-amd64']) == 1


def test_absent_checksum_list_is_refused(tmp_path):
    assert INTEGRITY.main([str(tmp_path), 'SHA256SUMS-amd64']) == 1


def test_binary_mode_marker_in_the_list_is_accepted(tmp_path):
    artifact(tmp_path)
    digest = hashlib.sha256(FILES['image-amd64.tar']).hexdigest()
    (tmp_path / 'SHA256SUMS-amd64').write_text(f'{digest} *image-amd64.tar\n')
    assert INTEGRITY.verify_artifact(tmp_path, 'SHA256SUMS-amd64') == ['image-amd64.tar']


def test_registry_consumption_verifies_artifact_checksums_before_pytest():
    jobs = yaml.safe_load((ROOT / '.github/workflows/verify.yml').read_text())['jobs']
    steps = jobs['registry-consumption']['steps']
    check_cmd = 'python3 tools/artifact_integrity.py dist SHA256SUMS-${{ matrix.architecture }}'
    check_indices = [i for i, step in enumerate(steps) if check_cmd in step.get('run', '')]
    pytest_index = next(i for i, step in enumerate(steps) if 'pytest tests/registry' in step.get('run', ''))
    assert len(check_indices) == 2
    assert check_indices[-1] < pytest_index
    first_check = steps[check_indices[0]]
    final_check = steps[check_indices[1]]
    assert first_check.get('id') == 'first-check'
    assert first_check.get('continue-on-error') is True
    assert final_check.get('if') == "steps.first-check.outcome != 'success'"
    assert not final_check.get('continue-on-error')
