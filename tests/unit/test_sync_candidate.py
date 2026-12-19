# SPDX-License-Identifier: Apache-2.0
"""Functional tests for livingproof.system_test.sync_candidate_env with real uv, offline."""
from __future__ import annotations

import base64
import email.parser
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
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
        "name": "livingproof", "version": "0.1", "locked": "0.1", "source": "lock"}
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


def test_source_is_judged_against_the_lock_not_the_image(image):
    # The image was built with a newer sim than the lock pins, then a candidate needs
    # nothing new: the sync puts the lock's sim back, which is "lock", not "upgraded".
    make_wheel(image["tmp"] / "wheels", SIM, "1.1")
    uv("pip", "install", "--python", str(image["base"] / "bin" / "python"), f"{SIM}==1.1")
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.0"])

    pkgs = by_name(sync(image, wheel))

    assert pkgs[SIM] == {"name": SIM, "version": "1.0", "locked": "1.0", "source": "lock"}
    assert pkgs["livingproof-verifier"]["source"] == "upgraded"


def test_a_floor_the_image_already_met_is_still_upgraded_from_the_lock(image):
    # The image already has sim 1.1, so against the image nothing changes; against the lock
    # (sim 1.0) the sync raised it to meet the candidate's floor.
    make_wheel(image["tmp"] / "wheels", SIM, "1.1")
    uv("pip", "install", "--python", str(image["base"] / "bin" / "python"), f"{SIM}==1.1")
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.1"])

    pkgs = by_name(sync(image, wheel))

    assert pkgs[SIM] == {"name": SIM, "version": "1.1", "locked": "1.0", "source": "upgraded"}


def test_a_package_the_lock_does_not_name_stays_the_images(image):
    make_wheel(image["tmp"] / "wheels", "livingproof-extra", "1.0")
    uv("pip", "install", "--python", str(image["base"] / "bin" / "python"), "livingproof-extra==1.0")
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.0"])

    pkgs = by_name(sync(image, wheel))

    assert pkgs["livingproof-extra"] == {
        "name": "livingproof-extra", "version": "1.0", "locked": "", "source": "image"}


@pytest.fixture
def recording_uv(tmp_path):
    """A uv that records each invocation as a JSON line, then runs the real uv."""
    log = tmp_path / "uv-calls.jsonl"
    shim = tmp_path / "uv-shim"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(log)!r}, 'a') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"os.execv({UV!r}, [{UV!r}, *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return shim, lambda: [json.loads(line) for line in log.read_text().splitlines()]


def test_the_lock_step_upgrades_the_candidate_package(image, recording_uv):
    # With a path-sourced candidate uv re-resolves it whether or not --upgrade-package names
    # it, so no resolved result tells the two apart (checked against real uv). The call
    # uv receives is what keeps the candidate upgraded, so it is observed at the process edge.
    shim, calls = recording_uv
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.1"])

    system_test.sync_candidate_env(
        uv_bin=shim, lock_dir=image["lock"], candidate_wheel=wheel,
        target_env=image["target"], base_env=image["base"],
    )

    locks = [call for call in calls() if "lock" in call[:1]]
    assert len(locks) == 1
    argv = locks[0]
    assert argv[argv.index("--upgrade-package") + 1] == "livingproof-verifier"
    assert [call[0] for call in calls() if call[0] in ("lock", "sync")] == ["lock", "sync"]


def test_a_livingproof_candidate_skips_the_lock_step(image, recording_uv):
    shim, calls = recording_uv
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof", "0.2", script=True)

    system_test.sync_candidate_env(
        uv_bin=shim, lock_dir=image["lock"], candidate_wheel=wheel,
        target_env=image["target"], base_env=image["base"],
    )

    assert not [call for call in calls() if call[0] == "lock"]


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


def test_write_floor_candidate_is_a_verifier_wheel_that_requires_the_floor(tmp_path):
    wheel = system_test.write_floor_candidate(tmp_path, "livingproof-sim>=5.1.1")
    assert wheel.name == "livingproof_verifier-999.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as zf:
        assert zf.testzip() is None
        meta = email.parser.Parser().parsestr(
            zf.read("livingproof_verifier-999.0.0.dist-info/METADATA").decode())
        record = zf.read("livingproof_verifier-999.0.0.dist-info/RECORD").decode().splitlines()
    assert meta["Name"] == "livingproof-verifier"
    assert meta.get_all("Requires-Dist") == ["livingproof-sim>=5.1.1"]
    assert {line.split(",")[0] for line in record} == {
        "livingproof_verifier-999.0.0.dist-info/METADATA",
        "livingproof_verifier-999.0.0.dist-info/WHEEL",
        "livingproof_verifier-999.0.0.dist-info/RECORD",
    }


def test_a_floor_candidate_syncs_with_real_uv_and_raises_the_floor(image):
    wheel = system_test.write_floor_candidate(image["tmp"] / "floor", f"{SIM}>=1.1")

    record = sync(image, wheel)

    assert system_test.check_upgrade(record, f"{SIM}>=1.1")["version"] == "1.1"
    assert record["verifier"] == "999.0.0"


def test_parse_sync_record_takes_the_last_line_and_refuses_no_record(capsys):
    record = {"verifier": "1.0", "packages": []}
    assert system_test.parse_sync_record("uv chatter\n" + json.dumps(record) + "\n") == record
    assert '"verifier": "1.0"' in capsys.readouterr().err
    for bad in ("", "uv chatter\n"):
        with pytest.raises(click.ClickException):
            system_test.parse_sync_record(bad)


def test_the_docker_args_mount_the_lock_the_wheel_and_this_file(tmp_path):
    lock = tmp_path / "lock"
    lock.mkdir()
    args = system_test.sync_docker_args(
        image="img:tag", candidate_dir=tmp_path / "cand", wheel_name="c-1.0-py3-none-any.whl",
        uv_bin="/usr/bin/uv", lock_dir=lock)
    assert f"{system_test.SYNC_SCRIPT}:/mnt/sync/livingproof_sync.py:ro" in args
    assert Path(system_test.SYNC_SCRIPT).is_file()
    assert f"{lock / 'uv.lock'}:/mnt/lock/uv.lock:ro" in args
    assert args[args.index("--entrypoint") + 1:args.index("--entrypoint") + 3] == [
        system_test.BASE_PYTHON, "img:tag"]
    assert args[args.index("--candidate-wheel") + 1] == "/mnt/candidate/c-1.0-py3-none-any.whl"
    assert args[args.index("--target-env") + 1] == system_test.SYNCED_ENV


def test_build_candidate_image_syncs_commits_and_always_removes_the_container(tmp_path):
    record = {"verifier": "11.4.0", "lock_sha256": "abc123", "packages": []}
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="uv chatter\n" + json.dumps(record) + "\n")

    got = system_test.build_candidate_image(
        base_image="base:tag", candidate_dir=tmp_path, wheel_name="v-11.4.0-py3-none-any.whl",
        uv_bin="/usr/bin/uv", lock_dir=tmp_path, container="c1", target_image="tested:1",
        runner=fake_run)

    assert got == record
    verbs = [c[1] for c in calls]
    assert verbs == ["rm", "create", "start", "commit", "rm"]
    create = calls[1]
    assert "--network" not in create
    assert "sync-candidate" in create
    assert calls[3][-2:] == ["c1", "tested:1"]
    assert f'ENTRYPOINT ["{system_test.SYNCED_ENV}/bin/livingproof"]' in calls[3]


def test_build_candidate_image_removes_the_container_when_the_sync_fails(tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == "start":
            raise subprocess.CalledProcessError(1, cmd)
        return SimpleNamespace(returncode=0, stdout="")

    with pytest.raises(subprocess.CalledProcessError):
        system_test.build_candidate_image(
            base_image="b", candidate_dir=tmp_path, wheel_name="w.whl", uv_bin="uv",
            lock_dir=tmp_path, container="c1", target_image="t", runner=fake_run)

    assert calls[-1][:3] == ["docker", "rm", "-f"]
    assert not [c for c in calls if c[1] == "commit"]


def test_raised_floor_check_syncs_the_old_lock_and_requires_the_upgrade(tmp_path, capsys):
    calls = []
    record = {"verifier": "999.0.0", "packages": [
        {"name": "livingproof-sim", "version": "5.1.1", "locked": "5.0.0", "source": "upgraded"}]}

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "git":
            return SimpleNamespace(returncode=0, stdout=f"content of {cmd[-1]}\n")
        return SimpleNamespace(returncode=0, stdout="uv chatter\n" + json.dumps(record) + "\n")

    got = system_test.raised_floor_check(
        image="img:tag", repo=tmp_path, work_dir=tmp_path, uv_bin="/usr/bin/uv", runner=fake_run)

    assert got == record
    rev = system_test.RAISED_FLOOR_LOCK_REV
    assert calls[0][-1] == f"{rev}:pyproject.toml"
    assert calls[1][-1] == f"{rev}:uv.lock"
    assert (tmp_path / "lock" / "uv.lock").read_text() == f"content of {rev}:uv.lock\n"
    docker = calls[2]
    assert docker[:3] == ["docker", "run", "--rm"]
    assert docker[docker.index("--entrypoint") + 2] == "img:tag"
    assert docker[-2:] == ["--require-upgrade", system_test.RAISED_FLOOR_REQUIREMENT]
    wheel = docker[docker.index("--candidate-wheel") + 1]
    assert wheel == "/mnt/candidate/livingproof_verifier-999.0.0-py3-none-any.whl"
    assert '"locked": "5.0.0"' in capsys.readouterr().err


def test_raised_floor_check_fails_when_the_sync_refuses(tmp_path):
    def fake_run(cmd, **kwargs):
        if cmd[0] == "docker":
            raise subprocess.CalledProcessError(1, cmd)
        return SimpleNamespace(returncode=0, stdout="x\n")

    with pytest.raises(click.ClickException):
        system_test.raised_floor_check(
            image="img:tag", repo=tmp_path, work_dir=tmp_path, uv_bin="uv", runner=fake_run)


def test_raised_floor_check_needs_uv_on_the_host(tmp_path, monkeypatch):
    monkeypatch.setattr(system_test.shutil, "which", lambda name: None)
    with pytest.raises(click.ClickException):
        system_test.raised_floor_check(image="img:tag", repo=tmp_path)


def test_raised_floor_check_command_passes_its_options_and_fails_with_the_check(monkeypatch, tmp_path):
    seen = {}

    def fake_check(**kwargs):
        seen.update(kwargs)
        if kwargs["requirement"] == "bad":
            raise click.ClickException("refused")

    monkeypatch.setattr(system_test, "raised_floor_check", fake_check)
    args = ["system-test", "raised-floor-check", "--image", "img:tag", "--repo", str(tmp_path)]
    assert CliRunner().invoke(cli.main, args).exit_code == 0
    assert seen == {"image": "img:tag", "repo": tmp_path,
                    "lock_rev": system_test.RAISED_FLOOR_LOCK_REV,
                    "requirement": system_test.RAISED_FLOOR_REQUIREMENT}
    assert CliRunner().invoke(cli.main, [*args, "--requirement", "bad"]).exit_code == 1


@pytest.mark.parametrize("command", ["sync-candidate", "build-candidate-image", "raised-floor-check"])
def test_the_workflow_commands_run_as_a_file_outside_the_package(command):
    # The reusable workflow runs this file from its own commit, with only click and
    # packaging, so an image or runner without the package can still use it.
    result = subprocess.run(
        [sys.executable, "-I", str(system_test.SYNC_SCRIPT), command, "--help"],
        capture_output=True, text=True, cwd="/",
    )
    assert result.returncode == 0


def test_an_image_package_the_older_lock_breaks_is_dropped_from_the_synced_env(image):
    """#444: the image carries evaluator-mcp, which an older lock's results cannot satisfy."""
    wheels = image["tmp"] / "wheels"
    make_wheel(wheels, "livingproof-extra", "1.0", [f"{SIM}>=1.1"])
    uv("pip", "install", "--python", str(image["base"] / "bin" / "python"),
       "livingproof-extra==1.0")
    wheel = make_wheel(image["tmp"] / "candidate", "livingproof-verifier", "2.0", [f"{SIM}>=1.0"])

    pkgs = by_name(sync(image, wheel))

    assert "livingproof-extra" not in pkgs
    assert pkgs[SIM]["version"] == "1.0"
    assert pkgs["livingproof"]["version"] == "0.1"
