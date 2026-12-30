# SPDX-License-Identifier: Apache-2.0
"""Playwright Chromium setup bounds hangs, retries failures, and keys cache by lock version."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("docs_browser", ROOT / "tools/docs_browser.py")
docs_browser = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(docs_browser)

STUB_UV = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
case " $* " in
  *" install-deps --dry-run "*)
    exit "${STUB_DEPS_RC:-0}"
    ;;
esac
outcome=$(head -n 1 "$STUB_PLAN")
sed -i 1d "$STUB_PLAN"
case "$outcome" in
  fail) echo "stub install failed" >&2; exit 23;;
  hang)
    sh -c 'echo "$$" > "$STUB_CHILD_PID"; exec sleep 60' &
    wait
    ;;
esac
exit 0
"""


def _setup_stub(tmp_path: Path, plan: list[str], *, deps_rc: int = 0) -> tuple[dict[str, str], Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text(STUB_UV, encoding="utf-8")
    uv.chmod(0o755)
    plan_file = tmp_path / "plan"
    plan_file.write_text("".join(f"{item}\n" for item in plan), encoding="utf-8")
    log_file = tmp_path / "calls.log"
    child_pid_file = tmp_path / "child.pid"
    overrides = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB_LOG": str(log_file),
        "STUB_PLAN": str(plan_file),
        "STUB_DEPS_RC": str(deps_rc),
        "STUB_CHILD_PID": str(child_pid_file),
    }
    return overrides, log_file


def test_cache_key_reads_locked_playwright_version_and_writes_github_output(tmp_path, capsys):
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text(
        'version = 1\n[[package]]\nname = "playwright"\nversion = "1.66.1"\n',
        encoding="utf-8",
    )
    out = tmp_path / "github_output"
    rc = docs_browser.main(["cache-key", "--lockfile", str(lockfile), "--github-output", str(out)])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "1.66.1"
    assert out.read_text(encoding="utf-8") == "version=1.66.1\n"
    assert docs_browser.locked_playwright_version()


def test_cache_key_errors_when_playwright_missing(tmp_path):
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text('version = 1\n[[package]]\nname = "ruff"\nversion = "0.14.2"\n')
    with pytest.raises(ValueError, match="playwright"):
        docs_browser.locked_playwright_version(lockfile)


def test_install_skips_with_deps_when_system_deps_are_present(tmp_path, monkeypatch):
    overrides, log_file = _setup_stub(tmp_path, ["ok"], deps_rc=0)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DOCS_BROWSER_EXECUTABLE", raising=False)
    rc = docs_browser.install_browser(cwd=tmp_path, attempts=2, timeout_seconds=10, retry_delay=0)
    assert rc == 0
    calls = log_file.read_text(encoding="utf-8").splitlines()
    assert any("install-deps --dry-run chromium" in c for c in calls)
    assert any(c.endswith("playwright install chromium") for c in calls)
    assert not any("--with-deps" in c for c in calls)


def test_install_runs_with_deps_and_retries_failure(tmp_path, monkeypatch):
    overrides, log_file = _setup_stub(tmp_path, ["fail", "ok"], deps_rc=1)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DOCS_BROWSER_EXECUTABLE", raising=False)
    rc = docs_browser.install_browser(cwd=tmp_path, attempts=3, timeout_seconds=10, retry_delay=0)
    assert rc == 0
    calls = log_file.read_text(encoding="utf-8").splitlines()
    install_calls = [c for c in calls if "playwright install " in c]
    assert len(install_calls) == 2
    assert all("--with-deps chromium" in c for c in install_calls)


def test_install_kills_hung_process_group_and_retries(tmp_path, monkeypatch):
    overrides, log_file = _setup_stub(tmp_path, ["hang", "ok"], deps_rc=1)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DOCS_BROWSER_EXECUTABLE", raising=False)
    started = time.monotonic()
    rc = docs_browser.install_browser(cwd=tmp_path, attempts=2, timeout_seconds=1, retry_delay=0)
    elapsed = time.monotonic() - started
    assert rc == 0
    assert elapsed < 15
    calls = log_file.read_text(encoding="utf-8").splitlines()
    assert sum("playwright install " in c for c in calls) == 2
    child_pid_file = tmp_path / "child.pid"
    assert child_pid_file.exists()
    pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_install_fails_after_exhausting_attempts(tmp_path, monkeypatch, capsys):
    overrides, _log_file = _setup_stub(tmp_path, ["fail", "fail"], deps_rc=0)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DOCS_BROWSER_EXECUTABLE", raising=False)
    rc = docs_browser.install_browser(cwd=tmp_path, attempts=2, timeout_seconds=10, retry_delay=0)
    assert rc == 23
    assert "failed after 2 attempts" in capsys.readouterr().err


def test_docs_browser_executable_override(tmp_path, monkeypatch, capsys):
    browser = tmp_path / "chromium"
    browser.write_text("", encoding="utf-8")
    monkeypatch.setenv("DOCS_BROWSER_EXECUTABLE", str(browser))
    assert docs_browser.install_browser(cwd=tmp_path) == 2
    assert "not an executable file" in capsys.readouterr().err

    browser.chmod(0o755)
    assert docs_browser.install_browser(cwd=tmp_path) == 0
    assert "skipping Playwright Chromium install" in capsys.readouterr().out

    monkeypatch.setenv("DOCS_BROWSER_EXECUTABLE", str(tmp_path / "missing"))
    assert docs_browser.install_browser(cwd=tmp_path) == 2
    assert "not an executable file" in capsys.readouterr().err
