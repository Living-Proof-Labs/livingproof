# SPDX-License-Identifier: Apache-2.0
"""Native installed-consumer tests with individual visible CI results."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARCH = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
EVIDENCE = (f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/"
            f"{os.environ['GITHUB_RUN_ID']}" if "GITHUB_RUN_ID" in os.environ else "local execution")


def clear_probe_records(records, selected):
    records.mkdir(parents=True, exist_ok=True)
    groups = {
        False: ("root-image", "combined-image", "wheel-source"),
        True: ("debian-12-slim", "debian-13-slim", "ubuntu-24.04"),
    }
    for debian, names in groups.items():
        if debian in selected:
            for name in names:
                (records / f"{name}.json").unlink(missing_ok=True)


@pytest.fixture(scope="session", autouse=True)
def fresh_probe_records(request):
    selected = {item.get_closest_marker("debian") is not None for item in request.session.items}
    clear_probe_records(ROOT / "dist/compatibility", selected)


def run(args, env=None):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env)
    print(result.stdout)
    print(result.stderr)
    assert result.returncode == 0
    return result.stdout


def docker():
    records = ROOT / "dist/compatibility"
    records.mkdir(exist_ok=True)
    args = ["docker", "run", "--rm"]
    if os.environ.get("PACKAGE_NETWORK"):
        args += ["--network", os.environ["PACKAGE_NETWORK"]]
    if os.environ.get("PACKAGE_PROXY_HOST"):
        args += ["--add-host", os.environ["PACKAGE_PROXY_HOST"]]
    for name in ("http_proxy", "https_proxy", "LIVINGPROOF_GITHUB_TOKEN"):
        if name in os.environ:
            args += ["-e", name]
    if os.environ.get("PACKAGE_CA_BUNDLE"):
        args += ["-v", f"{os.environ['PACKAGE_CA_BUNDLE']}:/run/ca:ro",
                 "-e", "SSL_CERT_FILE=/run/ca", "-e", "PIP_CERT=/run/ca"]
    return args + ["-v", f"{ROOT}/tools/apt-install.sh:/apt-install.sh:ro",
                   "-v", f"{ROOT}/tools/consumer_probe.py:/probe.py:ro",
                   "-v", f"{records}:/results", "-v", f"{ROOT}/dist:/packages:ro",
                   "-v", f"{ROOT}/artifacts/test-plugin:/test-plugin:ro",
                   "-v", f"{ROOT}/tools/test_plugin_lifecycle.py:/lifecycle.py:ro",
                   "-v", f"{ROOT}/tools/plugin_fixture.py:/plugin_fixture.py:ro",
                   "-e", f"COMPATIBILITY_HOST_MACHINE={platform.machine()}",
                   "-e", f"COMPATIBILITY_EVIDENCE={EVIDENCE}"]


@pytest.mark.parametrize("variant,mode", [("", "root")])
def test_saved_container(variant, mode):
    sys.path.insert(0, str(ROOT / "tools"))
    from probe_arguments import root_probe_arguments
    filename = "image"
    if os.environ.get("REGISTRY_IMAGES") == "true":
        image = json.loads((ROOT / f"dist/registry-{ARCH}.json").read_text())[mode]["image"]
        run(["docker", "pull", image])
    else:
        run(["docker", "load", "-i", str(ROOT / f"dist/{filename}-{ARCH}.tar")])
        version = next((ROOT / "dist").glob("livingproof-*.whl")).name.split("-")[1]
        image = f"ghcr.io/living-proof-labs/livingproof:{version}{variant}-{ARCH}"
    help_output = run([*docker(), image, "--help"])
    assert "report" in help_output
    assert "verifier" in help_output
    run([*docker(), "--user", f"{os.getuid()}:{os.getgid()}",
         *root_probe_arguments(ROOT),
         "--entrypoint", "python", image, "/probe.py", mode,
         f"/results/{mode}-image.json"])


@pytest.mark.debian
@pytest.mark.parametrize("distribution", ["debian:12-slim", "debian:13-slim", "ubuntu:24.04"])
def test_debian_plugins(distribution):
    # Only package assets, fixture data and this probe are mounted, never app source.
    command = ("set -eu; sh /apt-install.sh /packages/livingproof_*_all.deb /packages/python3-livingproof-common_*_all.deb; "
               "cd /tmp; /usr/bin/python3 /probe.py debian /results/"
               + distribution.replace(":", "-") + ".json")
    run([*docker(), distribution, "sh", "-c", command])


def test_wheel_source_and_plugin():
    run(["python", "tools/smoke.py"], env={**os.environ,
        "SMOKE_RECORD": str(ROOT / "dist/compatibility/wheel-source.json"),
        "COMPATIBILITY_EVIDENCE": EVIDENCE})


@pytest.mark.debian
def test_portable_debian_metadata():
    package, = (ROOT / "dist").glob("livingproof_*_all.deb")
    assert run(["dpkg-deb", "--field", str(package), "Architecture"]).strip() == "all"
    dependencies = run(["dpkg-deb", "--field", str(package), "Depends"])
    assert "python3-click" in dependencies
    assert "livingproof-capability-report" not in dependencies
    listing = run(["dpkg-deb", "--contents", str(package)])
    assert "usr/lib/python3/dist-packages/livingproof" in listing
    assert "entry_points.txt" in listing
    assert ".so" not in listing


@pytest.mark.debian
@pytest.mark.parametrize("distribution", ["debian:12-slim", "debian:13-slim", "ubuntu:24.04"])
def test_bash_completion_lifecycle(distribution):
    command = (
        "set -eu; sh /apt-install.sh bash-completion /packages/livingproof_*_all.deb /packages/python3-livingproof-common_*_all.deb; "
        "dpkg-query -S /usr/share/bash-completion/completions/livingproof; "
        "python3 /completion_probe.py absent; "
        "apt-get install -y $(python3 /plugin_fixture.py deb /test-plugin); "
        "python3 /completion_probe.py installed; "
        "apt-get remove -y $(dpkg-deb --field $(python3 /plugin_fixture.py deb /test-plugin) Package); "
        "python3 /completion_probe.py absent; "
        "apt-get remove -y livingproof; "
        "test ! -e /usr/share/bash-completion/completions/livingproof; "
        "bash --noprofile --norc -c 'source /usr/share/bash-completion/bash_completion; "
        "_completion_loader livingproof || :; "
        "! declare -F _livingproof_completion; ! command -v livingproof'"
    )
    run([*docker(), "-v", f"{ROOT}/tools/completion_probe.py:/completion_probe.py:ro",
         distribution, "sh", "-c", command])


@pytest.mark.debian
@pytest.mark.parametrize("distribution", ["debian:13-slim", "ubuntu:noble"])
def test_default_bash_startup_and_cli_recovery(distribution):
    command = ("sh /apt-install.sh --no-install-recommends python3 "
               "&& python3 /tools/completion_startup_probe.py")
    run([*docker(), "-v", f"{ROOT}/tools:/tools:ro", distribution, "sh", "-c", command])


@pytest.mark.debian
@pytest.mark.parametrize("distribution", ["debian:12-slim", "debian:13-slim", "ubuntu:24.04"])
@pytest.mark.skipif(os.environ.get("REPORTER_INTEROP") != "true", reason="Optional released Reporter interoperability; outside root distribution gate")
@pytest.mark.parametrize("mode", ["deb", "wheel"])
def test_explicit_plugin_management(distribution, mode):
    if mode == "deb":
        setup = ("sh /apt-install.sh ca-certificates /packages/livingproof_*_all.deb "
                 "/packages/python3-livingproof-common_*_all.deb; "
                 "python3 /management_probe.py deb")
    else:
        setup = ("sh /apt-install.sh ca-certificates python3-venv; "
                 "python3 -m venv /opt/test; "
                 "/opt/test/bin/pip install /packages/livingproof-*.whl "
                 "/packages/livingproof_common-*.whl; "
                 "PATH=/opt/test/bin:$PATH /opt/test/bin/python /management_probe.py wheel")
    run([*docker(), "-e", "DEBIAN_FRONTEND=noninteractive",
         "-v", f"{ROOT}/tools/plugin_management_probe.py:/management_probe.py:ro",
         distribution, "sh", "-c", "set -eu; " + setup])


@pytest.mark.debian
@pytest.mark.skipif(ARCH != "amd64", reason="Ubuntu archive fallback is amd64 only")
def test_apt_install_with_ubuntu_archive_blocked():
    # Fresh ubuntu:24.04 with archive.ubuntu.com unreachable must still install,
    # then restore the image's own sources (issue #77).
    command = (
        "set -eu; sh /apt-install.sh --no-install-recommends python3 2>/tmp/apt-install.err; "
        "python3 -c 'import sys; print(sys.version)'; "
        "grep -F 'using mirror http' /tmp/apt-install.err; "
        "grep -F 'URIs: http://archive.ubuntu.com/ubuntu/' /etc/apt/sources.list.d/ubuntu.sources; "
        "! grep -F azure /etc/apt/sources.list.d/ubuntu.sources"
    )
    run([*docker(),
         "--add-host", "archive.ubuntu.com:127.0.0.1",
         "--add-host", "security.ubuntu.com:127.0.0.1",
         "ubuntu:24.04", "sh", "-c", command])
