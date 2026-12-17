#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Overlay verified candidate wheels onto a released Living Proof runtime image."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import sys

ENV_KEY_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SUMS_LINE_PATTERN = re.compile(r"([0-9a-fA-F]{64})\s+[* ]?(.+)")
DEFAULT_ENTRYPOINT = ["livingproof"]
DEFAULT_CMD = ["--help"]

_CONTAINER_SCRIPT = r"""
set -eu
umask 022
py=/opt/livingproof/bin/python
if [ ! -x "$py" ]; then
  py=$(command -v python3 || command -v python)
fi
if [ -d /opt/livingproof/bin ]; then
  export PATH="/opt/livingproof/bin:${PATH}"
fi
"$py" -m pip install --no-deps --no-index --force-reinstall /mnt/wheels/*.whl
run_pip_check=$1
post_install=$2
shift 2
if [ "$run_pip_check" = "1" ]; then
  "$py" -m pip check
fi
if [ -n "$post_install" ]; then
  /bin/sh -eu -c "$post_install"
fi
for dir in "$@"; do
  mkdir -p "$dir"
  chmod 1777 "$dir"
done
if [ -d /opt/livingproof ]; then
  find /opt/livingproof \( -type d ! -perm -0005 -o -type f ! -perm -0004 -o -type f -perm /0111 ! -perm -0001 \) -exec chmod a+rX {} +
fi
""".strip()


class ImageOverlayError(Exception):
    """Raised when overlaying candidate wheels onto a runtime image fails."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_error_detail(exc: subprocess.CalledProcessError) -> str:
    parts = [part.strip() for part in (exc.stderr, exc.stdout) if isinstance(part, str) and part.strip()]
    return " | ".join(parts)


def _stderr_stream():
    try:
        sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return None
    return sys.stderr


def _run_docker(cmd: list[str], *, runner=None, **kwargs):
    if runner is None:
        runner = subprocess.run
    try:
        return runner(cmd, **kwargs)
    except FileNotFoundError as exc:
        raise ImageOverlayError("Docker CLI (`docker`) was not found on PATH.") from exc


def _run_docker_logged(cmd: list[str], *, runner=None) -> None:
    stream = _stderr_stream()
    if stream is not None:
        try:
            _run_docker(cmd, runner=runner, check=True, stdout=stream)
        except subprocess.CalledProcessError as exc:
            detail = _extract_error_detail(exc)
            suffix = f": {detail}" if detail else ""
            raise ImageOverlayError(
                f"Overlay image build failed during {' '.join(cmd[:2])}{suffix}: {exc}"
            ) from exc
        return

    try:
        res = _run_docker(cmd, runner=runner, check=False, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        detail = _extract_error_detail(exc)
        suffix = f": {detail}" if detail else ""
        raise ImageOverlayError(
            f"Overlay image build failed during {' '.join(cmd[:2])}{suffix}: {exc}"
        ) from exc
    if getattr(res, "stdout", None):
        sys.stderr.write(res.stdout)
    if getattr(res, "stderr", None):
        sys.stderr.write(res.stderr)
    if res.returncode != 0:
        err = subprocess.CalledProcessError(res.returncode, cmd, res.stdout, res.stderr)
        detail = _extract_error_detail(err)
        suffix = f": {detail}" if detail else ""
        raise ImageOverlayError(
            f"Overlay image build failed during {' '.join(cmd[:2])}{suffix}: {err}"
        ) from err


def verify_wheel_dir(wheel_dir: Path) -> tuple[list[Path], dict[str, str], str]:
    """Verify SHA256SUMS in ``wheel_dir`` and return ``(wheels, wheel_digests, manifest_sha256)``."""
    if not wheel_dir.is_dir():
        raise ImageOverlayError(
            f"Wheel directory does not exist: {wheel_dir}. "
            "Pass --wheel-dir pointing to a directory containing *.whl and SHA256SUMS."
        )
    resolved_root = wheel_dir.resolve()
    sums_path = wheel_dir / "SHA256SUMS"
    if sums_path.is_symlink():
        raise ImageOverlayError(
            f"Refusing symlinked SHA256SUMS in {wheel_dir}; copy real files into --wheel-dir."
        )
    if not sums_path.is_file():
        raise ImageOverlayError(
            f"Missing SHA256SUMS in {wheel_dir}. "
            f"Generate it first with: (cd {wheel_dir} && sha256sum *.whl > SHA256SUMS)"
        )

    entries: dict[str, str] = {}
    for lineno, raw in enumerate(sums_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = SUMS_LINE_PATTERN.fullmatch(line)
        if not match:
            raise ImageOverlayError(f"Malformed SHA256SUMS line at {sums_path}:{lineno}")
        digest_hex = match.group(1).lower()
        raw_name = match.group(2).strip()
        if raw_name.startswith("./"):
            raw_name = raw_name[2:]
        if (
            not raw_name
            or "\0" in raw_name
            or "/" in raw_name
            or "\\" in raw_name
            or raw_name in (".", "..")
        ):
            raise ImageOverlayError(
                f"Unsafe filename {match.group(2)!r} in {sums_path}:{lineno}; "
                "list basenames inside the wheel directory."
            )
        if raw_name in entries and entries[raw_name] != digest_hex:
            raise ImageOverlayError(
                f"Conflicting SHA256SUMS entries for {raw_name} in {sums_path}"
            )
        entries[raw_name] = digest_hex

    if not entries:
        raise ImageOverlayError(f"No entries found in {sums_path}")

    wheels = sorted(wheel_dir.glob("*.whl"))
    if not wheels:
        raise ImageOverlayError(f"No .whl files found in {wheel_dir}")

    for wheel in wheels:
        if wheel.is_symlink():
            raise ImageOverlayError(
                f"Refusing symlinked wheel {wheel.name} in {wheel_dir}; copy real files into --wheel-dir."
            )
        if wheel.name not in entries:
            raise ImageOverlayError(
                f"Wheel {wheel.name} is not listed in {sums_path}"
            )

    for filename in entries:
        target = wheel_dir / filename
        if target.is_symlink():
            raise ImageOverlayError(
                f"Refusing symlinked artifact {filename} in {wheel_dir}; copy real files into --wheel-dir."
            )
        if filename.endswith(".whl") and not target.is_file():
            raise ImageOverlayError(
                f"Listed wheel {filename} is missing from {wheel_dir}"
            )

    for filename, expected_digest in entries.items():
        target = wheel_dir / filename
        if target.is_symlink():
            raise ImageOverlayError(
                f"Refusing symlinked artifact {filename} in {wheel_dir}; copy real files into --wheel-dir."
            )
        if not target.is_file():
            continue
        if not target.resolve().is_relative_to(resolved_root):
            raise ImageOverlayError(
                f"Artifact {filename} resolves outside {wheel_dir}."
            )
        actual = _sha256_file(target)
        if actual != expected_digest:
            raise ImageOverlayError(
                f"Checksum mismatch for {filename}: expected {expected_digest}, got {actual}"
            )

    wheel_digests = {wheel.name: entries[wheel.name] for wheel in wheels}
    manifest_payload = json.dumps(sorted(wheel_digests.items()), separators=(",", ":")).encode()
    manifest_digest = hashlib.sha256(manifest_payload).hexdigest()
    return wheels, wheel_digests, manifest_digest


def parse_env_vars(raw_env: str) -> dict[str, str]:
    """Parse newline-separated ``KEY=VALUE`` environment assignments."""
    parsed: dict[str, str] = {}
    for raw_line in raw_env.split("\n"):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if not line.strip():
            continue
        if "=" not in line:
            raise ImageOverlayError(
                f"Invalid env entry {line!r}; expected KEY=VALUE on each line."
            )
        key, value = line.split("=", 1)
        if not ENV_KEY_PATTERN.fullmatch(key):
            raise ImageOverlayError(
                f"Invalid env variable name {key!r}; expected [A-Za-z_][A-Za-z0-9_]*."
            )
        if any(ch in value for ch in ("\0", "\n", "\r")):
            raise ImageOverlayError(f"Invalid control character in env value for {key}")
        parsed[key] = value
    return parsed


def parse_writable_dirs(raw_dirs: str) -> list[str]:
    """Parse whitespace-separated literal absolute directory paths."""
    dirs: list[str] = []
    seen: set[str] = set()
    for token in raw_dirs.split():
        if "\0" in token or "$" in token or not token.startswith("/") or token.startswith("//"):
            raise ImageOverlayError(
                f"writable-dirs entries must be literal absolute paths (got {token!r})"
            )
        posix_parts = PurePosixPath(token).parts
        if ".." in posix_parts:
            raise ImageOverlayError(
                f"writable-dirs path cannot contain '..' (got {token!r})"
            )
        normalized = posixpath.normpath(token)
        if normalized == "/":
            raise ImageOverlayError("writable-dirs cannot target '/'")
        if normalized not in seen:
            seen.add(normalized)
            dirs.append(normalized)
    return dirs


def docker_env_quote(value: str) -> str:
    """Format a Dockerfile ``ENV`` double-quoted literal without variable expansion."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _inspect_image_config(base_image: str, *, runner=None) -> dict | None:
    res = _run_docker(
        ["docker", "image", "inspect", "--format", "{{json .Config}}", base_image],
        runner=runner,
        check=False,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return None
    try:
        config = json.loads(res.stdout)
    except (TypeError, ValueError) as exc:
        raise ImageOverlayError(f"Invalid docker inspect output for {base_image}: {exc}") from exc
    return config if isinstance(config, dict) else {}


def _ensure_base_config(base_image: str, *, runner=None) -> tuple[list[str], list[str], str]:
    """Ensure ``base_image`` exists locally and return its ``(entrypoint, cmd, user)``."""
    config = _inspect_image_config(base_image, runner=runner)
    if config is None:
        _run_docker_logged(["docker", "pull", base_image], runner=runner)
        config = _inspect_image_config(base_image, runner=runner)
        if config is None:
            raise ImageOverlayError(f"Base image {base_image} not available after pull")

    entrypoint = config.get("Entrypoint")
    cmd = config.get("Cmd")
    if not isinstance(entrypoint, list) or not entrypoint:
        entrypoint = list(DEFAULT_ENTRYPOINT)
    if not isinstance(cmd, list) or not cmd:
        cmd = list(DEFAULT_CMD)
    user = str(config.get("User") or "")
    return [str(part) for part in entrypoint], [str(part) for part in cmd], user


def ensure_base_image(base_image: str, *, runner=None) -> tuple[list[str], list[str]]:
    """Ensure ``base_image`` exists locally and return its ``(entrypoint, cmd)``."""
    entrypoint, cmd, _ = _ensure_base_config(base_image, runner=runner)
    return entrypoint, cmd


def _query_verifier_version(image: str, *, runner=None) -> str:
    code = (
        "import importlib.metadata as m\n"
        "try:\n"
        "    print(m.version('livingproof-verifier'))\n"
        "except m.PackageNotFoundError:\n"
        "    print('')\n"
    )
    for python_bin in ("/opt/livingproof/bin/python", "python3"):
        res = _run_docker(
            ["docker", "run", "--rm", "--network", "none", "--entrypoint", python_bin, image, "-c", code],
            runner=runner,
            check=False,
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    return ""


def overlay_image(
    *,
    base_image: str,
    wheel_dir: Path,
    post_install: str = "",
    writable_dirs: list[str] | tuple[str, ...] = (),
    env_vars: dict[str, str] | None = None,
    target_image: str = "",
    run_id: str = "local",
    run_attempt: str = "1",
    check_deps: bool = True,
    runner=None,
) -> dict[str, object]:
    """Install verified wheels onto ``base_image`` via ``docker commit`` without a Dockerfile."""
    if not base_image.strip():
        raise ImageOverlayError("--base-image is required")

    wheels, wheel_digests, manifest_digest = verify_wheel_dir(wheel_dir)
    env_map = dict(env_vars or {})
    for key, value in env_map.items():
        if not ENV_KEY_PATTERN.fullmatch(key) or any(ch in value for ch in ("\0", "\n", "\r")):
            raise ImageOverlayError(
                f"Invalid env variable {key!r}; newlines, carriage returns, and NUL bytes are not allowed."
            )
    normalized_dirs = parse_writable_dirs(" ".join(writable_dirs))

    fingerprint_input = json.dumps(
        {
            "base_image": base_image,
            "manifest": manifest_digest,
            "post_install": post_install,
            "writable_dirs": normalized_dirs,
            "env": sorted(env_map.items()),
            "check_deps": check_deps,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    overlay_digest = hashlib.sha256(fingerprint_input).hexdigest()
    committed_image = target_image.strip() or (
        f"livingproof-system-test:overlay-{run_id}-{run_attempt}-{overlay_digest[:12]}"
    )
    container = f"livingproof-overlay-{run_id}-{run_attempt}-{overlay_digest[:8]}-{os.getpid()}"

    entrypoint, cmd, orig_user = _ensure_base_config(base_image, runner=runner)

    create_cmd = [
        "docker", "create",
        "--name", container,
    ]
    if orig_user:
        create_cmd.extend(["--user", "0:0"])
    for key, value in env_map.items():
        create_cmd.extend(["-e", f"{key}={value}"])
    create_cmd.extend([
        "-v", f"{wheel_dir.resolve()}:/mnt/wheels:ro",
        "--entrypoint", "/bin/sh",
        base_image,
        "-eu", "-c", _CONTAINER_SCRIPT, "_",
        "1" if check_deps else "0",
        post_install,
        *normalized_dirs,
    ])

    commit_cmd = [
        "docker", "commit",
        "--change", f"ENTRYPOINT {json.dumps(entrypoint)}",
        "--change", f"CMD {json.dumps(cmd)}",
    ]
    if orig_user:
        commit_cmd.extend(["--change", f"USER {orig_user}"])
    for key, value in env_map.items():
        commit_cmd.extend(["--change", f"ENV {key}={docker_env_quote(value)}"])
    commit_cmd.extend([container, committed_image])

    _run_docker(["docker", "rm", "-f", container], runner=runner, check=False, capture_output=True)
    try:
        try:
            _run_docker(create_cmd, runner=runner, check=True, capture_output=True, text=True)
            _run_docker_logged(["docker", "start", "-a", container], runner=runner)
            _run_docker(commit_cmd, runner=runner, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            detail = _extract_error_detail(exc)
            suffix = f": {detail}" if detail else ""
            raise ImageOverlayError(
                f"Overlay image build failed during {' '.join(exc.cmd[:2])}{suffix}: {exc}"
            ) from exc
    finally:
        _run_docker(["docker", "rm", "-f", container], runner=runner, check=False, capture_output=True)

    verifier_version = _query_verifier_version(committed_image, runner=runner)
    wheel_names = [wheel.name for wheel in wheels]
    wheel_name = wheel_names[0] if len(wheel_names) == 1 else ",".join(wheel_names)
    wheel_digest = wheel_digests[wheel_names[0]] if len(wheel_names) == 1 else manifest_digest
    return {
        "image": committed_image,
        "base_image": base_image,
        "wheels": wheel_names,
        "wheel_name": wheel_name,
        "wheel_sha256": wheel_digests,
        "wheel_digest": wheel_digest,
        "manifest_sha256": manifest_digest,
        "verifier": verifier_version,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-image", required=True)
    parser.add_argument("--wheel-dir", required=True, type=Path)
    parser.add_argument("--post-install", default="")
    parser.add_argument("--writable-dirs", default="")
    parser.add_argument("--env", default="")
    parser.add_argument("--target-image", default="")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    parser.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    parser.add_argument("--no-pip-check", action="store_true")
    args = parser.parse_args(argv)

    try:
        env_vars = parse_env_vars(args.env)
        writable_dirs = parse_writable_dirs(args.writable_dirs)
        info = overlay_image(
            base_image=args.base_image,
            wheel_dir=args.wheel_dir,
            post_install=args.post_install,
            writable_dirs=writable_dirs,
            env_vars=env_vars,
            target_image=args.target_image,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            check_deps=not args.no_pip_check,
        )
    except ImageOverlayError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
