# SPDX-License-Identifier: Apache-2.0
"""Build the native root container from verified installed-package inputs."""
import hashlib
import tomllib
from urllib.request import urlopen
import os
import platform
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCH = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]


def registry_runtime_packages(lock):
    """Registry wheels for the root package's runtime dependencies.

    URL-sourced dependencies such as livingproof-common are fetched separately.
    """
    root = next(package for package in lock["package"] if package["name"] == "livingproof")
    names = {item["name"] for item in root["dependencies"]}
    return [package for package in lock["package"]
            if package["name"] in names and "registry" in package.get("source", {})]


def _fetch_wheel(url):
    with urlopen(url, timeout=60) as response:
        return response.read()


def _wheel_distribution(filename):
    return filename.split("-", 1)[0]


def stage_locked_runtime_wheels(lock, wheels, fetch=_fetch_wheel):
    """Write locked runtime wheels, replacing any other version already present."""
    wheels = Path(wheels)
    for package in registry_runtime_packages(lock):
        asset, = package["wheels"]
        content = fetch(asset["url"])
        if "sha256:" + hashlib.sha256(content).hexdigest() != asset["hash"]:
            raise ValueError(f"Locked {package['name']} wheel checksum mismatch")
        filename = asset["url"].rsplit("/", 1)[1]
        distribution = _wheel_distribution(filename)
        for existing in list(wheels.glob("*.whl")):
            if _wheel_distribution(existing.name) == distribution and existing.name != filename:
                existing.unlink()
        (wheels / filename).write_bytes(content)


def build():
    from fetch_common import selection
    wheel, = (ROOT / "dist").glob("livingproof-*.whl")
    version = wheel.name.split("-")[1]
    wheels = ROOT / "dist/wheels"
    shutil.rmtree(wheels, ignore_errors=True)
    wheels.mkdir(parents=True)
    shutil.copyfile(wheel, ROOT / "dist/wheels" / wheel.name)
    common = ROOT / "dist" / selection()["wheel"]
    shutil.copyfile(common, ROOT / "dist/wheels" / common.name)
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    stage_locked_runtime_wheels(lock, ROOT / "dist/wheels")
    extra = []
    if os.environ.get("PACKAGE_NETWORK"):
        extra += ["--network", os.environ["PACKAGE_NETWORK"]]
    if os.environ.get("PACKAGE_PROXY_HOST"):
        extra += ["--add-host", os.environ["PACKAGE_PROXY_HOST"]]
    image = f"ghcr.io/living-proof-labs/livingproof:{version}-{ARCH}"
    subprocess.run(["docker", "build", *extra, "--target", "runtime",
                    "--build-arg", f"VERSION={version}", "-t", image, "."],
                   cwd=ROOT, check=True)
    subprocess.run(["docker", "save", "-o", str(ROOT / f"dist/image-{ARCH}.tar"),
                    image], check=True)



if __name__ == "__main__":
    build()
