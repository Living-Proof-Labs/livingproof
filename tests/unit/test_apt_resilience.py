# SPDX-License-Identifier: Apache-2.0
"""Installed distribution tests must survive an archive.ubuntu.com outage (issue #77).

tests/installed/test_distributions.py used to run a plain ``apt-get update -qq``
in Ubuntu containers. On amd64 that depends on archive.ubuntu.com alone. These
tests drive tools/apt-install.sh against a stub apt-get that fails update when
a configured source is down, and they check that the installed suite uses the
script instead of a bare update.
"""

import os
import re
import stat
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools/apt-install.sh"
INSTALLED = ROOT / "tests/installed/test_distributions.py"

UBUNTU_AMD64_SOURCES = """Types: deb
URIs: http://archive.ubuntu.com/ubuntu/
Suites: noble noble-updates noble-backports
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu/
Suites: noble-security
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
"""
UBUNTU_ARM64_SOURCES = UBUNTU_AMD64_SOURCES.replace(
    "http://archive.ubuntu.com/ubuntu/", "http://ports.ubuntu.com/ubuntu-ports/"
).replace("http://security.ubuntu.com/ubuntu/", "http://ports.ubuntu.com/ubuntu-ports/")
DEBIAN_SOURCES = """Types: deb
URIs: http://deb.debian.org/debian
Suites: bookworm bookworm-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
"""
UBUNTU_RELEASE = 'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nID=ubuntu\nVERSION_CODENAME=noble\n'
DEBIAN_RELEASE = (
    'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nID=debian\nVERSION_CODENAME=bookworm\n'
)

STUB = """#!/bin/sh
uris=$(grep -h '^URIs:' "$LPL_APT_SOURCES_DIR"/* | tr '\\n' ' ')
printf '%s | %s\\n' "$*" "$uris" >> "$STUB_LOG"
case " $* " in
  *" update "*)
    for host in $STUB_DOWN; do
      case "$uris" in *"$host"*) echo "E: Failed to fetch from $host" >&2; exit 100;; esac
    done;;
esac
exit 0
"""

HANGING_STUB = STUB.replace(
    'case "$uris" in *"$host"*) echo "E: Failed to fetch from $host" >&2; exit 100;; esac',
    'case "$uris" in *"$host"*) exec sleep 600;; esac',
)


def run(tmp_path, *, os_release, sources, arch, down, args=("python3",), stub_text=STUB, extra=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "apt-get"
    stub.write_text(stub_text)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    sources_dir = tmp_path / "sources.list.d"
    sources_dir.mkdir()
    name = "ubuntu.sources" if "ubuntu" in os_release else "debian.sources"
    (sources_dir / name).write_text(sources)
    release = tmp_path / "os-release"
    release.write_text(os_release)
    log = tmp_path / "apt.log"
    log.touch()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "LPL_APT_SOURCES_DIR": str(sources_dir),
        "LPL_OS_RELEASE": str(release),
        "LPL_APT_ARCH": arch,
        "STUB_LOG": str(log),
        "STUB_DOWN": " ".join(down),
        **(extra or {}),
    }
    result = subprocess.run(
        ["sh", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    calls = [line.split(" | ") for line in log.read_text().splitlines()]
    after = (sources_dir / name).read_text()
    return result, calls, after, sorted(p.name for p in sources_dir.iterdir())


def updates(calls):
    return [uris for call, uris in calls if " update" in f" {call}"]


def installs(calls):
    return [(call, uris) for call, uris in calls if " install " in f" {call} "]


def test_amd64_falls_back_to_another_mirror_when_archive_is_down(tmp_path):
    result, calls, after, names = run(
        tmp_path,
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=["archive.ubuntu.com", "security.ubuntu.com"],
        args=("--no-install-recommends", "python3"),
    )
    assert result.returncode == 0, result.stderr
    tried = updates(calls)
    assert "archive.ubuntu.com" in tried[0]
    assert len(tried) >= 2
    fallback = tried[-1]
    assert "archive.ubuntu.com" not in fallback.replace("azure.archive.ubuntu.com", "")
    assert "security.ubuntu.com" not in fallback
    assert "ports.ubuntu.com" not in fallback
    [(install, uris)] = installs(calls)
    assert uris == fallback
    assert install.endswith("install -y --no-install-recommends python3")
    assert after == UBUNTU_AMD64_SOURCES
    assert names == ["ubuntu.sources"]
    assert re.search(r"using .*(azure|mirror)", result.stderr), result.stderr


def test_amd64_fallback_serves_every_pocket_with_the_archive_keyring(tmp_path):
    seen = tmp_path / "seen"
    seen.mkdir()
    (tmp_path / "case").mkdir()
    copying_stub = STUB.replace(
        'case " $* " in',
        'cat "$LPL_APT_SOURCES_DIR"/* > "$SEEN/$(wc -l < "$STUB_LOG")"\ncase " $* " in',
    )
    assert copying_stub != STUB
    result, _, _, _ = run(
        tmp_path / "case",
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=["archive.ubuntu.com", "security.ubuntu.com"],
        stub_text=copying_stub,
        extra={"SEEN": str(seen)},
    )
    assert result.returncode == 0, result.stderr
    final = max(seen.iterdir(), key=lambda p: int(p.name)).read_text()
    assert re.search(r"^Suites: noble noble-updates noble-backports noble-security$", final, re.M)
    assert "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg" in final
    assert "Trusted" not in final and "allow-insecure" not in final.lower()


def test_every_update_retries_times_out_and_fails_on_any_index_error(tmp_path):
    result, calls, _, _ = run(
        tmp_path,
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=["archive.ubuntu.com"],
    )
    assert result.returncode == 0, result.stderr
    for call, _ in calls:
        assert re.search(r"-o Acquire::Retries=[1-9]", call), call
        assert re.search(r"-o Acquire::http::Timeout=[1-9][0-9]*", call), call
    for call, _ in calls:
        if " update" in f" {call}":
            assert "--error-on=any" in call, call


def test_amd64_uses_the_image_sources_when_archive_is_up(tmp_path):
    result, calls, after, _ = run(
        tmp_path,
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=[],
    )
    assert result.returncode == 0, result.stderr
    assert len(updates(calls)) == 1
    assert "archive.ubuntu.com" in updates(calls)[0]
    assert after == UBUNTU_AMD64_SOURCES


def test_amd64_fails_with_a_clear_message_when_every_mirror_is_down(tmp_path):
    result, calls, after, names = run(
        tmp_path,
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=["ubuntu.com", "kernel.org", "http"],
    )
    assert result.returncode != 0
    assert len(updates(calls)) >= 3
    assert not installs(calls)
    assert "every apt source failed" in result.stderr
    assert after == UBUNTU_AMD64_SOURCES
    assert names == ["ubuntu.sources"]


@pytest.mark.parametrize(
    ("os_release", "sources", "arch", "host"),
    [
        (UBUNTU_RELEASE, UBUNTU_ARM64_SOURCES, "arm64", "ports.ubuntu.com"),
        (DEBIAN_RELEASE, DEBIAN_SOURCES, "amd64", "deb.debian.org"),
    ],
    ids=["ubuntu-arm64-ports", "debian"],
)
def test_other_systems_keep_their_own_sources(tmp_path, os_release, sources, arch, host):
    ok, calls, after, _ = run(tmp_path, os_release=os_release, sources=sources, arch=arch, down=[])
    assert ok.returncode == 0, ok.stderr
    assert [host in uris for uris in updates(calls)] == [True]
    assert after == sources
    (tmp_path / "down").mkdir()
    down, calls, after, _ = run(
        tmp_path / "down", os_release=os_release, sources=sources, arch=arch, down=[host]
    )
    assert down.returncode != 0
    assert len(updates(calls)) == 1
    assert after == sources


def test_a_silently_dropped_archive_cannot_stall_the_fallback(tmp_path):
    assert HANGING_STUB != STUB
    started = time.monotonic()
    result, calls, after, _ = run(
        tmp_path,
        os_release=UBUNTU_RELEASE,
        sources=UBUNTU_AMD64_SOURCES,
        arch="amd64",
        down=["archive.ubuntu.com", "security.ubuntu.com"],
        stub_text=HANGING_STUB,
        extra={"LPL_APT_UPDATE_TIMEOUT": "2"},
    )
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 30
    # "archive.ubuntu.com" also matches azure.archive.ubuntu.com, so the image
    # sources and the first fallback both hang; the script must reach the next.
    assert len(updates(calls)) == 3
    assert "mirrors.edge.kernel.org" in updates(calls)[-1]
    [(_, uris)] = installs(calls)
    assert "mirrors.edge.kernel.org" in uris
    assert after == UBUNTU_AMD64_SOURCES


def test_every_update_attempt_has_a_default_time_bound_and_is_killed():
    text = SCRIPT.read_text()
    assert 'timeout -k 10 "${LPL_APT_UPDATE_TIMEOUT:-120}" apt-get' in text
    assert not re.search(r"timeout[^\n]*apt-get \$apt_options install", text)


def test_installed_distribution_tests_install_through_the_resilient_script():
    text = INSTALLED.read_text()
    assert "tools/apt-install.sh:/apt-install.sh:ro" in text
    assert "sh /apt-install.sh" in text
    assert not re.search(r"apt-get\s+update", text), text
    # Later plugin install/remove still uses apt-get against already-fetched lists.
    assert "apt-get install" in text
    assert "apt-get remove" in text


def test_debian_proof_jobs_that_run_apt_have_a_job_timeout():
    packages = yaml.safe_load((ROOT / ".github/workflows/packages.yml").read_text())["jobs"]
    verify = yaml.safe_load((ROOT / ".github/workflows/verify.yml").read_text())["jobs"]
    for job in (packages["debian-proof"], verify["consume-public-debian"]):
        timeout = job["timeout-minutes"]
        assert isinstance(timeout, int)
        assert 10 <= timeout <= 15, timeout
        assert any("task test:debian" in step.get("run", "") for step in job["steps"])
