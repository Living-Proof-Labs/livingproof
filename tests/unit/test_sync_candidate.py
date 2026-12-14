# SPDX-License-Identifier: Apache-2.0
"""Functional tests for livingproof.system_test.sync_candidate_env with real uv, offline."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import click
import pytest
from click.testing import CliRunner

from livingproof import cli, system_test

SIM = "livingproof-fixture-sim"
UV = shutil.which("uv")


def _record_line(path: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{path},sha256={digest},{len(data)}"


def make_wheel(out: Path, name: str, version: str, requires=(), script: bool = False) -> Path:
    """Write a minimal pure-Python wheel; script=True adds a livingproof command printing sys.prefix."""
    dist = name.replace("-", "_")
    info = f"{dist}-{version}.dist-info"
    module = f"{dist}_v{version.replace('.', '_')}"
    files = {f"{module}.py": b"import sys\n\ndef main():\n    print(sys.prefix)\n"}
    meta = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
    meta += [f"Requires-Dist: {req}" for req in requires]
    files[f"{info}/METADATA"] = ("\n".join(meta) + "\n").encode()
    files[f"{info}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    if script:
        files[f"{info}/entry_points.txt"] = f"[console_scripts]\nlivingproof = {module}:main\n".encode()
    record = [_record_line(path, data) for path, data in files.items()] + [f"{info}/RECORD,,"]
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    out.mkdir(parents=True, exist_ok=True)
    wheel = out / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return wheel


def uv(*args: str) -> None:
    subprocess.run([UV, *args], check=True, capture_output=True, text=True)


@pytest.fixture
def image(tmp_path, monkeypatch):
    """A base environment and a lock like the runtime image's, with a newer floor on the index."""
    assert UV, "uv runs this repository's tests, so it is on PATH"
    wheels = tmp_path / "wheels"
    for var in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL",
                "UV_DEFAULT_INDEX", "UV_INDEX"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("UV_FIND_LINKS", str(wheels))
    monkeypatch.setenv("UV_NO_INDEX", "1")
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    make_wheel(wheels, SIM, "1.0")
    make_wheel(wheels, "livingproof-verifier", "1.0", [f"{SIM}>=1.0"])
    make_wheel(wheels, "livingproof", "0.1", script=True)
    lock_dir = tmp_path / "lock"
    lock_dir.mkdir()
    (lock_dir / "pyproject.toml").write_text(
        '[project]\nname = "livingproof"\nversion = "0.1"\nrequires-python = ">=3.11"\n'
        "dependencies = []\n\n"
        f'[dependency-groups]\nimage = ["{SIM}>=1.0", "livingproof-verifier>=1.0"]\n'
        "\n[tool.hatch.build.hooks.custom]\npath = \"hatch_build.py\"\n",
        encoding="utf-8",
    )
    uv("lock", "--project", str(lock_dir))
    base = tmp_path / "opt-livingproof"
    uv("venv", "--python", sys.executable, str(base))
    uv("pip", "install", "--python", str(base / "bin" / "python"),
       "livingproof==0.1", f"{SIM}==1.0", "livingproof-verifier==1.0")
    # Released after the image was built: the lock does not have it.
    make_wheel(wheels, SIM, "1.1")
    return {"tmp": tmp_path, "lock": lock_dir, "base": base, "target": tmp_path / "synced-env"}


def sync(image, wheel: Path):
    return system_test.sync_candidate_env(
        uv_bin=Path(UV), lock_dir=image["lock"], candidate_wheel=wheel,
        target_env=image["target"], base_env=image["base"],
    )


def by_name(record):
    return {p["name"]: p for p in record["packages"]}


def test_sync_raises_a_floor_the_lock_does_not_meet_and_leaves_the_base_env(image):
    lock_before = (image["lock"] / "uv.lock").read_bytes()
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.1"])

    record = sync(image, wheel)

    pkgs = by_name(record)
    assert pkgs[SIM] == {"name": SIM, "version": "1.1", "locked": "1.0", "source": "upgraded"}
    assert pkgs["livingproof-verifier"]["version"] == "2.0"
    assert pkgs["livingproof-verifier"]["source"] == "upgraded"
    assert record["candidate"] == "livingproof-verifier"
    assert record["verifier"] == "2.0"
    assert record["lock_sha256"] != hashlib.sha256(lock_before).hexdigest()
    assert system_test.check_upgrade(record, f"{SIM}>=1.1")["version"] == "1.1"
    assert (image["lock"] / "uv.lock").read_bytes() == lock_before
    base_pkgs = system_test._list_livingproof_packages(image["base"] / "bin" / "python")
    assert base_pkgs[SIM] == "1.0"
    assert base_pkgs["livingproof-verifier"] == "1.0"


def test_sync_keeps_livingproof_and_its_command_runs_the_synced_env(image):
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.1"])

    record = sync(image, wheel)

    assert by_name(record)["livingproof"] == {
        "name": "livingproof", "version": "0.1", "locked": "0.1", "source": "image"}
    command = image["target"] / "bin" / "livingproof"
    out = subprocess.run([str(command)], check=True, capture_output=True, text=True).stdout
    assert Path(out.strip()) == image["target"]


def test_a_livingproof_candidate_resolves_its_own_floor(image):
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof", "0.2", [f"{SIM}>=1.1"], script=True)

    record = sync(image, wheel)

    pkgs = by_name(record)
    assert pkgs["livingproof"]["version"] == "0.2"
    assert pkgs["livingproof"]["source"] == "upgraded"
    assert pkgs[SIM]["version"] == "1.1"
    assert pkgs[SIM]["source"] == "upgraded"
    assert pkgs["livingproof-verifier"]["version"] == "1.0"


def _record(locked: str, synced: str):
    return {"packages": [{"name": SIM, "version": synced, "locked": locked, "source": "upgraded"}]}


@pytest.mark.parametrize("locked, synced", [("1.1", "1.1"), ("1.0", "1.0")])
def test_check_upgrade_refuses_a_lock_that_met_the_floor_or_an_env_that_does_not(locked, synced):
    with pytest.raises(click.ClickException):
        system_test.check_upgrade(_record(locked, synced), f"{SIM}>=1.1")


def test_check_upgrade_refuses_a_package_missing_from_the_env():
    with pytest.raises(click.ClickException):
        system_test.check_upgrade({"packages": []}, f"{SIM}>=1.1")


@pytest.mark.parametrize("synced, code", [("1.1", 0), ("1.0", 1)])
def test_sync_candidate_command_checks_each_required_upgrade(monkeypatch, tmp_path, synced, code):
    monkeypatch.setattr(system_test, "sync_candidate_env", lambda **kw: _record("1.0", synced))
    result = CliRunner().invoke(cli.main, [
        "system-test", "sync-candidate", "--uv-bin", "uv", "--lock-dir", str(tmp_path),
        "--candidate-wheel", str(tmp_path / "c-1.0-py3-none-any.whl"),
        "--target-env", str(tmp_path / "env"), "--require-upgrade", f"{SIM}>=1.1",
    ])
    assert result.exit_code == code
