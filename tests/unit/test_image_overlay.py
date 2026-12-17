# SPDX-License-Identifier: Apache-2.0
"""Unit tests for wheel overlay builds and T1/G1/Go1/Run Integrity cases."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from click.testing import CliRunner
import pytest

from livingproof import cli, image_overlay

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import overlay_test_cases  # noqa: E402


def _write_sums(directory: Path, names: list[str]) -> dict[str, str]:
    digests = {}
    lines = []
    for name in names:
        digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        digests[name] = digest
        lines.append(f"{digest}  {name}")
    (directory / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return digests


def test_verify_wheel_dir_accepts_single_wheel_and_sdist_bundle(tmp_path):
    single = tmp_path / "single"
    single.mkdir()
    (single / "pkg-1.0.0-py3-none-any.whl").write_bytes(b"wheel-1")
    digests = _write_sums(single, ["pkg-1.0.0-py3-none-any.whl"])

    wheels, got_digests, manifest = image_overlay.verify_wheel_dir(single)
    assert [w.name for w in wheels] == ["pkg-1.0.0-py3-none-any.whl"]
    assert got_digests == digests
    assert len(manifest) == 64

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "run-2.0.0-py3-none-any.whl").write_bytes(b"wheel-2")
    (bundle / "run-2.0.0.tar.gz").write_bytes(b"sdist-2")
    bundle_digests = _write_sums(bundle, ["run-2.0.0-py3-none-any.whl", "run-2.0.0.tar.gz"])
    wheels2, got_digests2, _ = image_overlay.verify_wheel_dir(bundle)
    assert [w.name for w in wheels2] == ["run-2.0.0-py3-none-any.whl"]
    assert got_digests2 == {"run-2.0.0-py3-none-any.whl": bundle_digests["run-2.0.0-py3-none-any.whl"]}


def test_verify_wheel_dir_rejects_missing_tampered_unlisted_or_unsafe_entries(tmp_path):
    with pytest.raises(image_overlay.ImageOverlayError, match="does not exist"):
        image_overlay.verify_wheel_dir(tmp_path / "missing")

    d = tmp_path / "d"
    d.mkdir()
    with pytest.raises(image_overlay.ImageOverlayError, match="Missing SHA256SUMS"):
        image_overlay.verify_wheel_dir(d)

    (d / "SHA256SUMS").write_text("", encoding="utf-8")
    with pytest.raises(image_overlay.ImageOverlayError, match="No entries"):
        image_overlay.verify_wheel_dir(d)

    (d / "SHA256SUMS").write_text("bad-line\n", encoding="utf-8")
    with pytest.raises(image_overlay.ImageOverlayError, match="Malformed"):
        image_overlay.verify_wheel_dir(d)

    (d / "SHA256SUMS").write_text(f"{'a' * 64}  ../escape.whl\n", encoding="utf-8")
    with pytest.raises(image_overlay.ImageOverlayError, match="Unsafe filename"):
        image_overlay.verify_wheel_dir(d)

    (d / "a-1.0-py3-none-any.whl").write_bytes(b"abc")
    (d / "SHA256SUMS").write_text(f"{'a' * 64}  other-1.0-py3-none-any.whl\n", encoding="utf-8")
    with pytest.raises(image_overlay.ImageOverlayError, match="not listed"):
        image_overlay.verify_wheel_dir(d)

    _write_sums(d, ["a-1.0-py3-none-any.whl"])
    (d / "a-1.0-py3-none-any.whl").write_bytes(b"tampered")
    with pytest.raises(image_overlay.ImageOverlayError, match="Checksum mismatch"):
        image_overlay.verify_wheel_dir(d)

    (d / "SHA256SUMS").write_text(f"{'b' * 64}  missing-1.0-py3-none-any.whl\n", encoding="utf-8")
    (d / "a-1.0-py3-none-any.whl").unlink()
    with pytest.raises(image_overlay.ImageOverlayError, match="No .whl files"):
        image_overlay.verify_wheel_dir(d)

    (d / "a-1.0-py3-none-any.whl").write_bytes(b"abc")
    digest_a = hashlib.sha256(b"abc").hexdigest()
    (d / "SHA256SUMS").write_text(
        f"{digest_a}  a-1.0-py3-none-any.whl\n{'b' * 64}  missing-1.0-py3-none-any.whl\n",
        encoding="utf-8",
    )
    with pytest.raises(image_overlay.ImageOverlayError, match="missing from"):
        image_overlay.verify_wheel_dir(d)


def test_verify_wheel_dir_rejects_symlinks(tmp_path):
    outside = tmp_path / "outside.whl"
    outside.write_bytes(b"outside")

    d1 = tmp_path / "sym-wheel"
    d1.mkdir()
    (d1 / "pkg-1.0-py3-none-any.whl").symlink_to(outside)
    _write_sums(d1, ["pkg-1.0-py3-none-any.whl"])
    with pytest.raises(image_overlay.ImageOverlayError, match="Refusing symlinked wheel"):
        image_overlay.verify_wheel_dir(d1)

    d2 = tmp_path / "sym-sums"
    d2.mkdir()
    real_sums = tmp_path / "REAL_SUMS"
    real_sums.write_text(f"{'a' * 64}  pkg-1.0-py3-none-any.whl\n", encoding="utf-8")
    (d2 / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    (d2 / "SHA256SUMS").symlink_to(real_sums)
    with pytest.raises(image_overlay.ImageOverlayError, match="Refusing symlinked SHA256SUMS"):
        image_overlay.verify_wheel_dir(d2)

    d3 = tmp_path / "sym-sdist"
    d3.mkdir()
    (d3 / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    (d3 / "pkg-1.0.tar.gz").symlink_to(outside)
    _write_sums(d3, ["pkg-1.0-py3-none-any.whl", "pkg-1.0.tar.gz"])
    with pytest.raises(image_overlay.ImageOverlayError, match="Refusing symlinked artifact"):
        image_overlay.verify_wheel_dir(d3)


def test_parse_env_vars_and_writable_dirs_validate_inputs():
    assert image_overlay.parse_env_vars("\nA=1\r\n\nB=hello=world\n") == {
        "A": "1",
        "B": "hello=world",
    }
    assert image_overlay.parse_env_vars("U=a\u2028b") == {"U": "a\u2028b"}
    assert image_overlay.docker_env_quote('a\\b"c$100') == '"a\\\\b\\"c\\$100"'

    for bad in ("NO_EQUALS", "1BAD=x", "BAD-KEY=x", "CR=a\rb", "NUL=a\0b"):
        with pytest.raises(image_overlay.ImageOverlayError):
            image_overlay.parse_env_vars(bad)

    assert image_overlay.parse_writable_dirs("/opt/a/.cache/  /opt/b /opt/a/.cache") == [
        "/opt/a/.cache",
        "/opt/b",
    ]
    for bad_dir in ("relative/path", "/", "/opt/../escape", "$VAR/.cache", "//net"):
        with pytest.raises(image_overlay.ImageOverlayError):
            image_overlay.parse_writable_dirs(bad_dir)


@pytest.mark.parametrize(
    ("case_name", "env_vars", "post_install", "writable_dirs"),
    [
        (
            "t1",
            {"LIVINGPROOF_BOOSTER_T1_ROOT": "/opt/livingproof-booster-t1"},
            "env -u LIVINGPROOF_BOOSTER_T1_ROOT python -m lpl_t1.runtime /opt/livingproof-booster-t1 --fetch --group playground",
            ["/opt/livingproof-booster-t1/.cache/t1-model"],
        ),
        (
            "g1",
            {},
            "env -u LIVINGPROOF_UNITREE_G1_ROOT python -c 'pass' \"$LIVINGPROOF_UNITREE_G1_ROOT\"",
            ["/opt/livingproof-g1/.cache/g1-model"],
        ),
        (
            "go1",
            {"LIVINGPROOF_GO1_DATA_ROOT": "/opt/livingproof-go1"},
            "python -m lpl_go1.prepare",
            ["/opt/livingproof-go1/.cache/go1-model"],
        ),
        (
            "run-integrity",
            {},
            "",
            [],
        ),
    ],
)
def test_overlay_image_covers_t1_g1_go1_and_run_integrity_cases(
    tmp_path, case_name, env_vars, post_install, writable_dirs
):
    cases = overlay_test_cases.prepare_cases(tmp_path / "cases")
    wheel_dir = cases[case_name]
    calls = []
    inspect_calls = 0

    def fake_run(cmd, **kwargs):
        nonlocal inspect_calls
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            inspect_calls += 1
            if inspect_calls == 1:
                return SimpleNamespace(returncode=1, stdout="")
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"Entrypoint": ["livingproof"], "Cmd": ["--help"], "User": ""}),
            )
        if cmd[:2] == ["docker", "run"] and "-c" in cmd:
            return SimpleNamespace(returncode=0, stdout="20.6.0\n")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    result = image_overlay.overlay_image(
        base_image="ghcr.io/living-proof-labs/livingproof:17.0.20@sha256:" + "a" * 64,
        wheel_dir=wheel_dir,
        post_install=post_install,
        writable_dirs=writable_dirs,
        env_vars=env_vars,
        run_id="99",
        run_attempt="2",
        runner=fake_run,
    )

    assert result["image"].startswith("livingproof-system-test:overlay-99-2-")
    assert result["verifier"] == "20.6.0"
    assert len(result["wheels"]) == 1
    assert result["wheel_name"] == result["wheels"][0]
    assert result["wheel_digest"] == result["wheel_sha256"][result["wheels"][0]]

    verbs = [cmd[1] for cmd in calls if cmd[0] == "docker"]
    assert verbs == ["image", "pull", "image", "rm", "create", "start", "commit", "rm", "run"]

    create_cmd = next(c for c in calls if c[:2] == ["docker", "create"])
    assert "--user" not in create_cmd
    assert f"{wheel_dir.resolve()}:/mnt/wheels:ro" in create_cmd
    for key, val in env_vars.items():
        assert f"{key}={val}" in create_cmd
    assert post_install in create_cmd
    for wdir in writable_dirs:
        assert wdir in create_cmd
    container_script = create_cmd[create_cmd.index("-c") + 1]
    assert "--no-deps --no-index --force-reinstall /mnt/wheels/*.whl" in container_script
    assert '"$py" -m pip check' in container_script
    assert "chmod 1777" in container_script
    assert "find /opt/livingproof" in container_script
    assert "chmod a+rX" in container_script

    commit_cmd = next(c for c in calls if c[:2] == ["docker", "commit"])
    assert 'ENTRYPOINT ["livingproof"]' in commit_cmd
    assert 'CMD ["--help"]' in commit_cmd
    assert not any(arg.startswith("USER ") for arg in commit_cmd)
    for key, val in env_vars.items():
        assert f'ENV {key}="{val}"' in commit_cmd


def test_overlay_image_preserves_non_root_user_and_multi_wheel_outputs(tmp_path):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    (wheel_dir / "a-1.0-py3-none-any.whl").write_bytes(b"wheel-a")
    (wheel_dir / "b-2.0-py3-none-any.whl").write_bytes(b"wheel-b")
    _write_sums(wheel_dir, ["a-1.0-py3-none-any.whl", "b-2.0-py3-none-any.whl"])

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"Entrypoint": ["livingproof"], "Cmd": ["--help"], "User": "1000:1000"}),
            )
        if cmd[:2] == ["docker", "run"]:
            return SimpleNamespace(returncode=0, stdout="20.6.0\n")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    result = image_overlay.overlay_image(
        base_image="local:nonroot",
        wheel_dir=wheel_dir,
        runner=fake_run,
    )
    create_cmd = next(c for c in calls if c[:2] == ["docker", "create"])
    commit_cmd = next(c for c in calls if c[:2] == ["docker", "commit"])
    assert "--user" in create_cmd and create_cmd[create_cmd.index("--user") + 1] == "0:0"
    assert "USER 1000:1000" in commit_cmd
    assert result["wheel_name"] == "a-1.0-py3-none-any.whl,b-2.0-py3-none-any.whl"
    assert result["wheel_digest"] == result["manifest_sha256"]


def test_overlay_image_rejects_control_chars_and_handles_missing_docker(tmp_path):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    (wheel_dir / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    _write_sums(wheel_dir, ["pkg-1.0-py3-none-any.whl"])

    for bad_val in ("a\nb", "a\rb", "a\0b"):
        with pytest.raises(image_overlay.ImageOverlayError, match="Invalid env variable"):
            image_overlay.overlay_image(
                base_image="local:base",
                wheel_dir=wheel_dir,
                env_vars={"FOO": bad_val},
                runner=lambda *a, **k: pytest.fail("docker should not be invoked"),
            )

    def missing_docker(cmd, **kwargs):
        raise FileNotFoundError(cmd[0])

    with pytest.raises(image_overlay.ImageOverlayError, match="not found on PATH"):
        image_overlay.overlay_image(
            base_image="local:base",
            wheel_dir=wheel_dir,
            runner=missing_docker,
        )


def test_overlay_image_streams_logs_to_stderr_keeping_stdout_clean_json_and_errors_include_detail(
    tmp_path, monkeypatch, capsys
):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    (wheel_dir / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    _write_sums(wheel_dir, ["pkg-1.0-py3-none-any.whl"])

    def logging_run(cmd, **kwargs):
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="{}")
        if cmd[:2] == ["docker", "create"]:
            return SimpleNamespace(returncode=0, stdout="container-id-123\n", stderr="")
        if cmd[:2] == ["docker", "start"]:
            return SimpleNamespace(returncode=0, stdout="Successfully installed pkg-1.0\n", stderr="")
        if cmd[:2] == ["docker", "commit"]:
            return SimpleNamespace(returncode=0, stdout="sha256:commit123\n", stderr="")
        if cmd[:2] == ["docker", "run"]:
            return SimpleNamespace(returncode=0, stdout="20.6.0\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(image_overlay.subprocess, "run", logging_run)
    rc = image_overlay.main(["--base-image", "local:base", "--wheel-dir", str(wheel_dir)])
    assert rc == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["image"].startswith("livingproof-system-test:overlay-")
    assert "container-id-123" not in captured.out
    assert "Successfully installed pkg-1.0" in captured.err

    calls = []

    def failing_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="{}")
        if cmd[:2] == ["docker", "start"]:
            return SimpleNamespace(
                returncode=1,
                stdout="pkg 1.0 requires nonexistent-dep, which is not installed.\n",
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with pytest.raises(image_overlay.ImageOverlayError, match="requires nonexistent-dep"):
        image_overlay.overlay_image(
            base_image="local:base",
            wheel_dir=wheel_dir,
            runner=failing_run,
        )

    verbs = [c[1] for c in calls if c[0] == "docker"]
    assert "pull" not in verbs
    assert "commit" not in verbs
    assert verbs[-1] == "rm"


def test_overlay_cli_and_standalone_script_invocation(tmp_path, monkeypatch):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    (wheel_dir / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    _write_sums(wheel_dir, ["pkg-1.0-py3-none-any.whl"])

    seen = {}

    def fake_overlay(**kwargs):
        seen.update(kwargs)
        return {
            "image": "out:1",
            "base_image": kwargs["base_image"],
            "wheels": ["pkg-1.0-py3-none-any.whl"],
            "wheel_name": "pkg-1.0-py3-none-any.whl",
            "wheel_sha256": {"pkg-1.0-py3-none-any.whl": "deadbeef"},
            "wheel_digest": "deadbeef",
            "manifest_sha256": "cafebabe",
            "verifier": "20.6.0",
        }

    monkeypatch.setattr(image_overlay, "overlay_image", fake_overlay)
    res = CliRunner().invoke(
        cli.main,
        [
            "system-test",
            "overlay-image",
            "--base-image", "img:1",
            "--wheel-dir", str(wheel_dir),
            "--env", "FOO=bar",
            "--writable-dirs", "/opt/a /opt/b",
            "--post-install", "echo hi",
        ],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["image"] == "out:1"
    assert seen["env_vars"] == {"FOO": "bar"}
    assert seen["writable_dirs"] == ["/opt/a", "/opt/b"]
    assert seen["post_install"] == "echo hi"

    standalone = subprocess.run(
        [sys.executable, "-I", str(ROOT / "src/livingproof/image_overlay.py"), "--help"],
        capture_output=True,
        text=True,
        cwd="/",
        check=False,
    )
    assert standalone.returncode == 0
    assert "--wheel-dir" in standalone.stdout

    # Candidate-sync mounts only system_test.py as a single standalone file (/mnt/sync/livingproof_sync.py).
    import shutil

    isolated = tmp_path / "isolated"
    isolated.mkdir()
    mounted_sync = isolated / "livingproof_sync.py"
    shutil.copy2(ROOT / "src/livingproof/system_test.py", mounted_sync)
    sync_help = subprocess.run(
        [sys.executable, "-I", str(mounted_sync), "--help"],
        capture_output=True,
        text=True,
        cwd="/",
        check=False,
    )
    assert sync_help.returncode == 0, sync_help.stderr
    assert "sync-candidate" in sync_help.stdout

