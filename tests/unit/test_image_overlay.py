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


def test_parse_env_vars_and_writable_dirs_validate_inputs():
    assert image_overlay.parse_env_vars("\nA=1\n\nB=hello=world\n") == {
        "A": "1",
        "B": "hello=world",
    }
    assert image_overlay.docker_env_quote('a\\b"c$100') == '"a\\\\b\\"c\\$100"'

    for bad in ("NO_EQUALS", "1BAD=x", "BAD-KEY=x"):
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
            "python -m lpl_t1.runtime /opt/livingproof-booster-t1 --fetch --group playground",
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
                stdout=json.dumps({"Entrypoint": ["livingproof"], "Cmd": ["--help"]}),
            )
        if cmd[:2] == ["docker", "run"] and "-c" in cmd:
            return SimpleNamespace(returncode=0, stdout="20.6.0\n")
        return SimpleNamespace(returncode=0, stdout="")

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

    verbs = [cmd[1] for cmd in calls if cmd[0] == "docker"]
    assert verbs == ["image", "pull", "image", "rm", "create", "start", "commit", "rm", "run"]

    create_cmd = next(c for c in calls if c[:2] == ["docker", "create"])
    assert "--user" in create_cmd and create_cmd[create_cmd.index("--user") + 1] == "0:0"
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
    for key, val in env_vars.items():
        assert f'ENV {key}="{val}"' in commit_cmd


def test_overlay_image_skips_pull_when_base_present_and_cleans_up_on_failure(tmp_path):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    (wheel_dir / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    _write_sums(wheel_dir, ["pkg-1.0-py3-none-any.whl"])

    calls = []

    def failing_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="{}")
        if cmd[:2] == ["docker", "start"]:
            raise subprocess.CalledProcessError(1, cmd)
        return SimpleNamespace(returncode=0, stdout="")

    with pytest.raises(image_overlay.ImageOverlayError, match="docker start"):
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
            "wheel_sha256": {"pkg-1.0-py3-none-any.whl": "deadbeef"},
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
