# SPDX-License-Identifier: Apache-2.0
"""The livingproof image pins follow the release the repository is on (system-test default, devcontainer)."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("image_pins", ROOT / "tools/image_pins.py")
PINS = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = PINS
spec.loader.exec_module(PINS)

DIGEST = "@sha256:" + "a" * 64


def _repo(tmp_path, default_version, devcontainer_version):
    action = tmp_path / ".github/actions/system-test"
    action.mkdir(parents=True)
    (action / "system_test.py").write_text(
        "DEFAULT_IMAGE_REF = (\n"
        f'    "ghcr.io/living-proof-labs/livingproof:{default_version}"\n'
        f'    "{DIGEST}"\n)\n'
    )
    (tmp_path / ".devcontainer").mkdir()
    (tmp_path / ".devcontainer/devcontainer.json").write_text(
        f'{{"image": "ghcr.io/living-proof-labs/livingproof:{devcontainer_version}-development{DIGEST}"}}\n'
    )
    return tmp_path


def _tagged(path, *tags):
    """Commit the files, then add one empty commit per tag, oldest tag first."""
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run([*git, "add", "-A"], cwd=path, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "files"], cwd=path, check=True)
    for tag in tags:
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", tag], cwd=path, check=True)
        subprocess.run([*git, "tag", tag], cwd=path, check=True)


def test_pins_in_both_files_are_read_with_their_versions(tmp_path):
    root = _repo(tmp_path, "7.0.0", "6.1.2")
    assert PINS.pinned_versions(root) == {
        ".github/actions/system-test/system_test.py": ["7.0.0"],
        ".devcontainer/devcontainer.json": ["6.1.2"],
    }


def test_a_file_without_a_digest_pin_is_an_error(tmp_path):
    root = _repo(tmp_path, "7.0.0", "7.0.0")
    (root / ".devcontainer/devcontainer.json").write_text('{"image": "ghcr.io/living-proof-labs/livingproof:latest"}')
    with pytest.raises(ValueError, match="devcontainer.json pins no livingproof image"):
        PINS.pinned_versions(root)


def test_the_newest_release_tag_is_the_release_the_repository_is_on(tmp_path):
    root = _repo(tmp_path, "7.0.0", "7.0.0")
    _tagged(root, "v6.0.5", "v7.0.0", "not-a-release")
    assert PINS.latest_release(root) == "7.0.0"


def test_a_repository_without_release_tags_has_no_release(tmp_path):
    root = _repo(tmp_path, "7.0.0", "7.0.0")
    _tagged(root, "not-a-release")
    assert PINS.latest_release(root) is None


@pytest.mark.parametrize(
    ("default", "devcontainer", "behind"),
    [
        ("7.0.0", "7.0.0", []),
        ("6.0.5", "7.0.0", ["system_test.py"]),
        ("7.0.0", "6.0.3", ["devcontainer.json"]),
        ("6.0.3", "6.0.3", ["system_test.py", "devcontainer.json"]),
        ("7.1.0", "7.0.9", []),
    ],
)
def test_a_pin_a_major_behind_is_reported(tmp_path, default, devcontainer, behind):
    root = _repo(tmp_path, default, devcontainer)
    stale = PINS.stale_pins(root, "7.0.4")
    assert [name.split("/")[-1].split(":")[0] for name in stale] == behind


def test_a_pin_a_minor_behind_is_reported_and_a_patch_behind_is_not(tmp_path):
    assert PINS.stale_pins(_repo(tmp_path / "a", "7.0.9", "7.0.9"), "7.1.0")
    assert not PINS.stale_pins(_repo(tmp_path / "b", "7.1.0", "7.1.0"), "7.1.3")


def test_the_repository_pins_are_not_behind_the_release_it_is_on():
    release = PINS.latest_release(ROOT)
    if release is None:
        if os.environ.get("CI"):
            pytest.fail("CI must check out release tags (fetch-depth: 0) to compare the image pins")
        pytest.skip("no release tags in this checkout")
    assert PINS.stale_pins(ROOT, release) == [], (
        "bump these image pins to the newest release (tag and digest together)"
    )
