# SPDX-License-Identifier: Apache-2.0
"""Shared image pin-only merges do not produce another image release."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release_boundary', ROOT / 'tools/release_boundary.py')
BOUNDARY = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = BOUNDARY
spec.loader.exec_module(BOUNDARY)

DIGEST = 'ab' * 32
RUNTIME_SOURCE = '.github/actions/system-test/system_test.py'


def _config(version, digest=DIGEST, **extra):
    config = {
        'name': 'Living Proof Labs',
        'image': f'ghcr.io/living-proof-labs/livingproof:{version}-development@sha256:{digest}',
        'remoteUser': 'vscode',
        **extra,
    }
    return json.dumps(config, indent=2) + '\n'


class Repository:
    """A real git history shaped like main: releases tagged, PRs merged with merge commits."""

    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.email', 'dev@example.com')
        self.git('config', 'user.name', 'dev')
        (path / '.devcontainer').mkdir()
        self.write('.devcontainer/devcontainer.json', _config('2.7.0'))
        (path / RUNTIME_SOURCE).parent.mkdir(parents=True)
        self.write(RUNTIME_SOURCE, _runtime('2.7.0'))
        self.write('src.py', 'print(1)\n')
        self.commit('feat: the release')
        self.git('tag', 'v2.7.1')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.path, text=True).strip()

    def write(self, name, text):
        (self.path / name).write_text(text)

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-m', message)

    def merge(self, message, **files):
        """Merge a one-commit branch the way the PR merge does."""
        self.git('checkout', '-b', 'topic')
        for name, text in files.items():
            self.write(name.replace('__', '/'), text)
        self.commit(message)
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', '-m', f'{message} (#1)', 'topic')
        self.git('branch', '-D', 'topic')


def _pin(version):
    return {'.devcontainer__devcontainer.json': _config(version, digest='cd' * 32)}


def _runtime(version, digest=DIGEST, image="ghcr.io/living-proof-labs/livingproof"):
    return (
        "# A pinned image used by the default runtime.\n"
        "DEFAULT_IMAGE_REF = (\n"
        f'    "{image}:{version}"\n'
        f'    "@sha256:{digest}"\n'
        ")\n"
        'DEFAULT_IMAGE_PLATFORMS = ("linux/amd64", "linux/arm64")\n'
    )


def _runtime_pin(text):
    return {RUNTIME_SOURCE.replace("/", "__"): text}


def test_default_runtime_pin_bump_after_a_release_needs_no_release(tmp_path):
    repo = Repository(tmp_path / "repo")
    repo.merge("chore(deps): bump default runtime", **_runtime_pin(_runtime("2.7.1", "cd" * 32)))
    result = BOUNDARY.classify(cwd=repo.path)
    assert result["release_needed"] is False, result


def test_consecutive_runtime_and_development_pin_merges_need_no_release(tmp_path):
    repo = Repository(tmp_path / "repo")
    repo.merge("chore(deps): bump development image", **_pin("2.7.1"))
    repo.merge("chore(deps): bump default runtime", **_runtime_pin(_runtime("2.7.1", "cd" * 32)))
    assert BOUNDARY.classify(cwd=repo.path)["release_needed"] is False


def test_other_changes_in_the_runtime_file_still_release(tmp_path):
    repo = Repository(tmp_path / "repo")
    runtime = _runtime("2.7.1", "cd" * 32).replace('"linux/arm64"', '"linux/s390x"')
    repo.merge("chore(deps): bump default runtime and change supported platforms", **_runtime_pin(runtime))
    assert BOUNDARY.classify(cwd=repo.path)["release_needed"] is True


def test_runtime_pin_from_an_unexpected_image_still_releases(tmp_path):
    repo = Repository(tmp_path / "repo")
    runtime = _runtime("2.7.1", "cd" * 32, image="ghcr.io/other/livingproof")
    repo.merge("chore(deps): change runtime image", **_runtime_pin(runtime))
    assert BOUNDARY.classify(cwd=repo.path)["release_needed"] is True


def test_runtime_tag_only_or_digest_only_change_still_releases(tmp_path):
    for name, runtime in (
        ("tag", _runtime("2.7.1")),
        ("digest", _runtime("2.7.0", "cd" * 32)),
    ):
        repo = Repository(tmp_path / name)
        repo.merge("chore(deps): incomplete runtime pin", **_runtime_pin(runtime))
        assert BOUNDARY.classify(cwd=repo.path)["release_needed"] is True


def test_real_release_after_the_runtime_pin_bump_still_releases(tmp_path):
    repo = Repository(tmp_path / "repo")
    repo.merge("chore(deps): bump default runtime", **_runtime_pin(_runtime("2.7.1", "cd" * 32)))
    repo.merge("fix: change runtime behavior", **{"src.py": "print(2)\n"})
    assert BOUNDARY.classify(cwd=repo.path)["release_needed"] is True


def test_a_pin_bump_after_a_release_needs_no_release(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('chore(deps): update image to v2.7.1', **_pin('2.7.1'))
    result = BOUNDARY.classify(cwd=repo.path)
    assert result['release_needed'] is False, result


def test_several_consecutive_pin_bumps_need_no_release(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('chore(deps): update image to v2.7.1', **_pin('2.7.1'))
    repo.merge('chore(deps): update image to v2.7.2', **_pin('2.7.2'))
    assert BOUNDARY.classify(cwd=repo.path)['release_needed'] is False


def test_a_real_change_after_a_pin_bump_still_releases(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('chore(deps): update image to v2.7.1', **_pin('2.7.1'))
    repo.merge('fix: a real change', **{'src.py': 'print(2)\n'})
    assert BOUNDARY.classify(cwd=repo.path)['release_needed'] is True


def test_a_pin_bump_that_also_touches_other_files_still_releases(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('chore(deps): bump and more', **_pin('2.7.1'), **{'src.py': 'print(2)\n'})
    assert BOUNDARY.classify(cwd=repo.path)['release_needed'] is True


def test_other_devcontainer_edits_still_release(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('feat: add an extension',
               **{'.devcontainer__devcontainer.json': _config('2.7.0', remoteUser='root')})
    assert BOUNDARY.classify(cwd=repo.path)['release_needed'] is True


def test_an_image_that_is_not_a_pinned_development_image_still_releases(tmp_path):
    repo = Repository(tmp_path / 'repo')
    other = _config('2.7.1').replace('livingproof:2.7.1-development', 'other:latest')
    repo.merge('chore(deps): odd image', **{'.devcontainer__devcontainer.json': other})
    assert BOUNDARY.classify(cwd=repo.path)['release_needed'] is True


def test_no_unreleased_commits_keeps_the_release_decision_to_semantic_release(tmp_path):
    repo = Repository(tmp_path / 'repo')
    result = BOUNDARY.classify(cwd=repo.path)
    assert result['release_needed'] is True and result['commits'] == []


def test_unreadable_history_keeps_the_normal_release(tmp_path):
    (tmp_path / 'empty').mkdir()
    subprocess.check_call(['git', 'init', '-q'], cwd=tmp_path / 'empty')
    assert BOUNDARY.classify(cwd=tmp_path / 'empty')['release_needed'] is True


def test_the_job_step_publishes_the_decision(tmp_path):
    repo = Repository(tmp_path / 'repo')
    repo.merge('chore(deps): update image to v2.7.1', **_pin('2.7.1'))
    output = tmp_path / 'output'
    subprocess.run([sys.executable, str(ROOT / 'tools/release_boundary.py')], cwd=repo.path,
                   env={'PATH': '/usr/bin:/bin', 'GITHUB_OUTPUT': str(output)}, check=True,
                   capture_output=True)
    assert output.read_text() == 'release-needed=false\n'
