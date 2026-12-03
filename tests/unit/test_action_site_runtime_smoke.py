# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

SPEC = importlib.util.spec_from_file_location(
    "smoke", Path(__file__).parents[2] / "tools/action_site_runtime_smoke.py"
)
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def test_exact_objects_ignore_worktree_source_and_bytecode(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "-q")
    (repo / "src").mkdir()
    (repo / "tools").mkdir()
    (repo / "src/site_action.py").write_text("reviewed = True\n")
    (repo / "tools/site_fixture.py").write_text("reviewed = True\n")
    (repo / ".gitignore").write_text("*.pyc\nignored.py\n")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    revision = git("rev-parse", "HEAD")
    (repo / "src/site_action.py").write_text("raise RuntimeError('worktree')")
    (repo / "tools/site_fixture.pyc").write_bytes(b"untrusted bytecode")
    (repo / "src/ignored.py").write_text("raise RuntimeError('ignored')")
    staged = tmp_path / "staged"
    smoke.stage_source(repo, staged, revision)
    assert smoke.regular_bytes(staged) == {
        "src/site_action.py": b"reviewed = True\n",
        "tools/site_fixture.py": b"reviewed = True\n",
    }
    (repo / "src/link").symlink_to("site_action.py")
    git("add", "src/link")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "link")
    with pytest.raises(ValueError, match="Unsafe Git"):
        smoke.stage_source(repo, tmp_path / "refused", git("rev-parse", "HEAD"))


@pytest.mark.parametrize("kind", ["file", "directory", "fifo", "hardlink"])
@pytest.mark.parametrize("tree", ["inputs", "output"])
def test_refuses_linked_or_nonregular_trees(tmp_path, kind, tree):
    import os

    root = tmp_path / tree
    root.mkdir()
    target = tmp_path / "outside"
    target.write_text("not evidence")
    link = root / "entry"
    if kind == "file":
        link.symlink_to(target)
    elif kind == "directory":
        link.symlink_to(tmp_path, target_is_directory=True)
    elif kind == "fifo":
        os.mkfifo(link)
    else:
        os.link(target, link)
    with pytest.raises(ValueError, match="Nonregular or linked"):
        smoke.digests(root)


@pytest.mark.parametrize(
    "platform,arch,digest",
    [
        (
            "linux/x86_64",
            "amd64",
            "2900bb77dd4286f4bd36e841074152b6371c5d504a12418080a49cb3d718be67",
        ),
        (
            "linux/aarch64",
            "arm64",
            "013cef97b67a9ae37848f47d2185a3a871bce4cb2045df121f45e71c4e40f1b1",
        ),
    ],
)
def test_native_manifest_bound_to_exact_index(platform, arch, digest):
    assert smoke.native_image(platform) == (arch, smoke.REGISTRY + "@sha256:" + digest)


def test_refuses_other_platform():
    with pytest.raises(ValueError, match="Native Linux"):
        smoke.native_image("darwin/arm64")



@pytest.mark.parametrize("name", (
    "livingproof", "livingproof-capability-report", "jsonschema", "livingproof-common",
))
def test_rejects_mismatch_in_any_actual_installed_version(name):
    installed = {
        "livingproof": "2.2.23", "livingproof-capability-report": "5.0.12",
        "jsonschema": "4.26.0", "livingproof-common": "1.0.57",
    }
    assert smoke.checked_versions(json.dumps(installed)) == installed
    installed[name] = "0.0.0"
    with pytest.raises(ValueError, match="Unexpected installed runtime versions"):
        smoke.checked_versions(json.dumps(installed))


def test_refuses_modified_runtime_index_bytes(tmp_path, monkeypatch):
    original = Path(smoke.__file__).with_name("action_site_runtime_index.json")
    altered = tmp_path / original.name
    altered.write_bytes(original.read_bytes() + b"\n")
    monkeypatch.setattr(smoke, "__file__", str(tmp_path / "action_site_runtime_smoke.py"))
    with pytest.raises(ValueError, match="do not match reviewed immutable digest"):
        smoke.native_image("linux/amd64")
