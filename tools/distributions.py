# SPDX-License-Identifier: Apache-2.0
"""Build the native root container from verified installed-package inputs."""
import hashlib
import tomllib
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
import os
import platform
import shutil
import subprocess
from pathlib import Path
from packaging.markers import Marker
from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

ROOT = Path(__file__).resolve().parents[1]
ARCH = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]


def _locked_package(candidates, dependency):
    """The lock entry a dependency resolves to.

    A marker-forked lock lists a name once per fork; the dependency then names the
    version, otherwise the entry whose resolution markers hold for this interpreter.
    """
    if "version" in dependency:
        candidates = [p for p in candidates if p.get("version") == dependency["version"]]
    if len(candidates) > 1:
        candidates = [p for p in candidates if any(
            Marker(marker).evaluate() for marker in p.get("resolution-markers", []))]
    if len(candidates) != 1:
        raise ValueError(f"Cannot select one locked {dependency['name']}")
    return candidates[0]


def registry_runtime_packages(lock):
    """Native dependency closure for the root and image-only group.

    Common is already supplied by its verified locked-wheel staging.
    """
    packages = {}
    for package in lock["package"]:
        packages.setdefault(package["name"], []).append(package)
    root, = packages["livingproof"]
    pending = list(root["dependencies"]) + root.get("dev-dependencies", {}).get("image", [])
    selected = {}
    expanded = set()
    while pending:
        dependency = pending.pop()
        if dependency.get("marker") and not Marker(dependency["marker"]).evaluate():
            continue
        name = dependency["name"]
        if name not in selected:
            selected[name] = _locked_package(packages[name], dependency)
            pending.extend(selected[name].get("dependencies", []))
        # A requested extra (mujoco needs etils[epath]) adds that extra's dependencies.
        for extra in dependency.get("extra", []):
            if (name, extra) not in expanded:
                expanded.add((name, extra))
                pending.extend(selected[name].get("optional-dependencies", {}).get(extra, []))
    return [package for name, package in sorted(selected.items())
            if name != "livingproof-common"]


def _wheel_filename(url):
    """The wheel's file name. Index URLs encode ``+`` in local versions as ``%2B``."""
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


def native_wheel(package):
    ranks = {tag: index for index, tag in enumerate(sys_tags())}
    candidates = []
    for wheel in package["wheels"]:
        tags = parse_wheel_filename(_wheel_filename(wheel["url"]))[3]
        matches = [ranks[tag] for tag in tags if tag in ranks]
        if matches:
            candidates.append((min(matches), wheel["url"], wheel))
    if not candidates:
        raise ValueError(f"No locked native wheel for {package['name']}")
    return min(candidates, key=lambda item: item[:2])[2]


def _fetch_wheel(url):
    with urlopen(url, timeout=60) as response:
        return response.read()


def _wheel_distribution(filename):
    return filename.split("-", 1)[0]


def stage_locked_runtime_wheels(lock, wheels, fetch=_fetch_wheel):
    """Write locked runtime wheels, replacing any other version already present."""
    wheels = Path(wheels)
    for package in registry_runtime_packages(lock):
        asset = native_wheel(package)
        content = fetch(asset["url"])
        if "sha256:" + hashlib.sha256(content).hexdigest() != asset["hash"]:
            raise ValueError(f"Locked {package['name']} wheel checksum mismatch")
        filename = _wheel_filename(asset["url"])
        distribution = _wheel_distribution(filename)
        for existing in list(wheels.glob("*.whl")):
            if _wheel_distribution(existing.name) == distribution and existing.name != filename:
                existing.unlink()
        (wheels / filename).write_bytes(content)


def stage_wheels():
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
    (wheels / "image-requirements.txt").write_text(image_requirements(lock))
    return version


def image_requirements(lock):
    """One exact requirement per image group entry for this interpreter, at its locked version.

    Extras the group requests are kept (``livingproof-sim-mujoco[media]==6.1.0``), so the
    offline install also installs the extra's dependencies, which the closure stages.
    Read from the lock rather than the staged closure, which leaves out Common (staged by its
    own verified wheel step) although the group declares it.
    """
    packages = {}
    for package in lock["package"]:
        packages.setdefault(package["name"], []).append(package)
    root, = packages["livingproof"]
    lines = []
    for item in root.get("dev-dependencies", {}).get("image", []):
        if not item.get("marker") or Marker(item["marker"]).evaluate():
            locked = _locked_package(packages[item["name"]], item)
            extras = ",".join(sorted(item.get("extra", [])))
            name = f"{item['name']}[{extras}]" if extras else item["name"]
            lines.append(f"{name}=={locked['version']}\n")
    return "".join(lines)


def build():
    version = stage_wheels()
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
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage-only", action="store_true")
    if parser.parse_args().stage_only:
        stage_wheels()
    else:
        build()
