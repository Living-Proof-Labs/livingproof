# SPDX-License-Identifier: Apache-2.0
"""Install and cache-key the locked Playwright Chromium browser for docs checks."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def locked_playwright_version(lock_path: Path | None = None) -> str:
    """Return the locked Playwright version from ``uv.lock``."""
    path = lock_path or ROOT / "uv.lock"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for package in data.get("package", []):
        if package.get("name") == "playwright":
            version = package.get("version")
            if isinstance(version, str) and version:
                return version
    raise ValueError(f"playwright package version not found in {path}")


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def _run_bounded(cmd: list[str], timeout_seconds: float, *, cwd: Path = ROOT) -> int:
    proc = subprocess.Popen(cmd, cwd=cwd, start_new_session=True, text=True)
    try:
        return proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        raise


def _playwright_cmd(*args: str) -> list[str]:
    return [
        "uv",
        "run",
        "--locked",
        "--no-sync",
        "--no-python-downloads",
        "--group",
        "docs-test",
        "playwright",
        *args,
    ]


def _deps_already_installed(timeout_seconds: float, *, cwd: Path = ROOT) -> bool:
    try:
        proc = subprocess.Popen(
            _playwright_cmd("install-deps", "--dry-run", "chromium"),
            cwd=cwd,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            return proc.wait(timeout=timeout_seconds) == 0
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc)
            return False
    except OSError:
        return False


def install_browser(
    *,
    cwd: Path = ROOT,
    attempts: int | None = None,
    timeout_seconds: float | None = None,
    retry_delay: float | None = None,
    dry_run_timeout: float | None = None,
) -> int:
    """Install Playwright Chromium with bounded per-attempt timeout and retries."""
    override = os.environ.get("DOCS_BROWSER_EXECUTABLE", "").strip()
    if override:
        override_path = Path(override)
        if not (override_path.is_file() and os.access(override_path, os.X_OK)):
            print(
                f"DOCS_BROWSER_EXECUTABLE={override!r} is not an executable file; "
                "set it to an executable browser path or unset it to install Playwright Chromium.",
                file=sys.stderr,
            )
            return 2
        print(f"Using DOCS_BROWSER_EXECUTABLE={override}; skipping Playwright Chromium install.")
        return 0

    max_attempts = (
        attempts
        if attempts is not None
        else int(os.environ.get("LPL_PLAYWRIGHT_ATTEMPTS", "3"))
    )
    if max_attempts < 1:
        raise ValueError("attempts must be at least 1")
    attempt_timeout = (
        timeout_seconds
        if timeout_seconds is not None
        else float(os.environ.get("LPL_PLAYWRIGHT_TIMEOUT", "180"))
    )
    delay = (
        retry_delay
        if retry_delay is not None
        else float(os.environ.get("LPL_PLAYWRIGHT_RETRY_DELAY", "10"))
    )
    probe_timeout = (
        dry_run_timeout
        if dry_run_timeout is not None
        else float(os.environ.get("LPL_PLAYWRIGHT_DRY_RUN_TIMEOUT", "30"))
    )

    last_code = 1
    for attempt in range(1, max_attempts + 1):
        with_deps = not _deps_already_installed(probe_timeout, cwd=cwd)
        cmd = _playwright_cmd(
            "install",
            *(["--with-deps"] if with_deps else []),
            "chromium",
        )
        try:
            rc = _run_bounded(cmd, attempt_timeout, cwd=cwd)
        except subprocess.TimeoutExpired:
            last_code = 124
            print(
                f"docs_browser: attempt {attempt}/{max_attempts} timed out after "
                f"{attempt_timeout:g}s",
                file=sys.stderr,
            )
        else:
            if rc == 0:
                return 0
            last_code = rc
            print(
                f"docs_browser: attempt {attempt}/{max_attempts} exited with status {rc}",
                file=sys.stderr,
            )
        if attempt < max_attempts and delay > 0:
            time.sleep(delay)

    print(
        f"docs_browser: Playwright Chromium install failed after {max_attempts} attempts "
        f"(last status {last_code}). Re-run `task docs:test:browser` or set "
        "DOCS_BROWSER_EXECUTABLE=/path/to/chromium.",
        file=sys.stderr,
    )
    return last_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    cache_cmd = sub.add_parser("cache-key", help="Print the locked Playwright version")
    cache_cmd.add_argument("--lockfile", type=Path, default=None)
    cache_cmd.add_argument("--github-output", type=Path, default=None)

    sub.add_parser("install", help="Install Playwright Chromium with bounded timeout and retry")

    args = parser.parse_args(argv)
    if args.command == "cache-key":
        version = locked_playwright_version(args.lockfile)
        print(version)
        if args.github_output is not None:
            with args.github_output.open("a", encoding="utf-8") as handle:
                handle.write(f"version={version}\n")
        return 0
    return install_browser()


if __name__ == "__main__":
    raise SystemExit(main())
