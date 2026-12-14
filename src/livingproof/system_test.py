# SPDX-License-Identifier: Apache-2.0
"""Decisions the reusable system test makes, so a CI wrapper only forwards its inputs."""
import hashlib
from importlib.metadata import PackageNotFoundError, entry_points, version
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib

import click
from packaging.requirements import Requirement
from packaging.utils import parse_wheel_filename
from packaging.version import Version

SIM_GROUP = "livingproof.sims"
VERIFIER = "livingproof-verifier"
# The mock fixture runs three cases; each expects the verdict its evaluator is built to give.
MOCK_CASES = (("pass", "PASS"), ("fail", "FAIL"), ("advisory", "INCONCLUSIVE"))
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")


def plan_cases(sim="mock", expected=""):
    """Return the matrix of cases to run: the three mock cases, or one caller-defined case."""
    if not expected and sim == "mock":
        return {"include": [{"mock": mock, "verdict": verdict} for mock, verdict in MOCK_CASES]}
    if expected not in VERDICTS:
        raise click.ClickException(
            f"A run with simulator {sim!r} needs an expected verdict of "
            f"{', '.join(VERDICTS)}; got {expected!r}"
        )
    return {"include": [{"mock": "pass", "verdict": expected}]}


def require_verifier(expected):
    """Fail unless the installed livingproof-verifier is exactly the version asked for."""
    try:
        installed = version(VERIFIER)
    except PackageNotFoundError:
        raise click.ClickException(f"{VERIFIER} is not installed, the run asked for {expected!r}")
    if installed != expected:
        raise click.ClickException(
            f"Installed {VERIFIER} is {installed!r}, the run asked for {expected!r}"
        )
    return installed


def require_simulator(sim):
    """Fail unless a simulator entry point named sim is installed."""
    names = sorted(entry.name for entry in entry_points(group=SIM_GROUP))
    if sim not in names:
        raise click.ClickException(f"missing {sim} simulator entry point: {names}")


def stage_inputs(root, config="", evaluators=""):
    """Resolve the caller's config and evaluator paths inside the downloaded inputs folder."""
    names = evaluators.split()
    if not config and not names:
        return {"config": "", "evaluators": ""}
    base = Path(root).resolve()
    if not base.is_dir():
        raise click.ClickException(
            "config and evaluators are paths inside the inputs artifact, "
            f"but {root} was not downloaded; pass inputs-artifact"
        )

    def inside(name):
        path = (base / name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(base):
            raise click.ClickException(f"{name!r} must stay inside the inputs artifact")
        if not path.is_file():
            raise click.ClickException(f"{name!r} is not in the inputs artifact")
        return str(path)

    return {
        "config": inside(config) if config else "",
        "evaluators": " ".join(inside(name) for name in names),
    }


@click.group("system-test")
def system_test():
    """Checks the reusable system test runs on its own inputs and on the image under test."""


@system_test.command()
@click.option("--sim", default="mock", show_default=True)
@click.option("--expected", default="", help="Expected verdict: PASS, FAIL or INCONCLUSIVE.")
def plan(sim, expected):
    """Print the case matrix as JSON."""
    click.echo(json.dumps(plan_cases(sim, expected), separators=(",", ":")))


@system_test.command("require-verifier")
@click.option("--expected", required=True, help="Verifier version the image must report.")
def require_verifier_command(expected):
    """Fail unless the installed livingproof-verifier is the expected version."""
    click.echo(require_verifier(expected))


@system_test.command("require-simulator")
@click.option("--sim", required=True)
def require_simulator_command(sim):
    """Fail unless the image provides the simulator."""
    require_simulator(sim)


@system_test.command("stage-inputs")
@click.option("--root", required=True, type=click.Path(), help="Folder the inputs artifact was downloaded to.")
@click.option("--config", default="", help="Config path inside the inputs artifact.")
@click.option("--evaluators", default="", help="Space-separated evaluator descriptor paths inside it.")
def stage_inputs_command(root, config, evaluators):
    """Print config= and evaluators= lines with absolute paths."""
    for key, value in stage_inputs(root, config, evaluators).items():
        click.echo(f"{key}={value}")


def _canonical(name: str) -> str:
    """Return the PEP 503 normalized form of a distribution name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _prepare_temp_pyproject(pyproject_path: Path, candidate_pkg: str, wheel_path: Path) -> bool:
    """Set the wheel source and return whether a new candidate-only group is needed."""
    text = pyproject_path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    skip_section = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            skip_section = stripped == "[tool.hatch.build.hooks.custom]"
        if not skip_section:
            out.append(line)
    updated = "".join(out)
    extra_group = False
    if candidate_pkg != "livingproof":
        image = data.get("dependency-groups", {}).get("image", [])
        extra_group = not any(
            isinstance(dep, str) and _canonical(Requirement(dep).name) == candidate_pkg
            for dep in image
        )
        if extra_group:
            # The image runs Python 3.12, but the project lock also covers Python 3.11.
            dependency = json.dumps(f"{candidate_pkg}; python_version == '3.12'")
            updated, count = re.subn(
                r"(?m)^\[dependency-groups\][ \t]*$",
                lambda match: f"{match.group()}\nsystem-test-candidate = [{dependency}]",
                updated,
                count=1,
            )
            if count != 1:
                raise click.ClickException("System-test lock is missing [dependency-groups].")
        entry = f'{candidate_pkg} = {{ path = "{wheel_path}" }}\n'
        if "sources" in data.get("tool", {}).get("uv", {}):
            updated = updated.replace("[tool.uv.sources]\n", f"[tool.uv.sources]\n{entry}", 1)
        else:
            updated = updated.rstrip() + f"\n\n[tool.uv.sources]\n{entry}"
    pyproject_path.write_text(updated, encoding="utf-8")
    return extra_group


def _locked_versions(lock_path: Path) -> dict[str, str]:
    """Return {canonical_name: version} for the livingproof* packages pinned in a uv.lock."""
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    return {
        _canonical(pkg["name"]): pkg["version"]
        for pkg in data.get("package", [])
        if _canonical(pkg["name"]).startswith("livingproof") and "version" in pkg
    }


def _list_livingproof_packages(python_bin: Path, runner=subprocess.run) -> dict[str, str]:
    """Return {canonical_name: version} for all livingproof* packages in python_bin's env."""
    code = (
        "import importlib.metadata as m, json, re; "
        "names = {}; "
        "[names.__setitem__(re.sub(r'[-_.]+', '-', d.metadata['Name']).lower(), d.version) "
        "for d in m.distributions()]; "
        "print(json.dumps({k: v for k, v in names.items() if k.startswith('livingproof')}))"
    )
    res = runner([str(python_bin), "-I", "-c", code], check=True, capture_output=True, text=True)
    return json.loads(res.stdout)


def _relocate_scripts(target_env: Path, base_env: Path) -> None:
    """Point scripts copied from base_env at target_env's interpreter.

    Installers write the absolute interpreter path into each script, so a copied
    bin/livingproof would still run base_env's packages, not the synced ones.
    """
    old = str(base_env / "bin" / "python").encode()
    new = str(target_env / "bin" / "python").encode()
    for script in (target_env / "bin").iterdir():
        if script.is_symlink() or not script.is_file():
            continue
        data = script.read_bytes()
        if not data.startswith(b"#!"):
            continue
        head, sep, body = data.partition(b"\n")
        # uv writes a two-line sh launcher when the interpreter path is long.
        if b"/bin/sh" in head:
            second, sep2, rest = body.partition(b"\n")
            head = head + sep + second.replace(old, new)
            sep, body = sep2, rest
        else:
            head = head.replace(old, new)
        script.write_bytes(head + sep + body)


def check_upgrade(record: dict[str, object], requirement: str) -> dict[str, str]:
    """Require that the lock did not satisfy requirement and the synced environment does.

    Returns the package's record entry. This is how CI shows the sync raised a floor.
    """
    req = Requirement(requirement)
    name = _canonical(req.name)
    entry = next((p for p in record["packages"] if p["name"] == name), None)
    if entry is None:
        raise click.ClickException(f"{name} is not in the synced environment")
    locked = entry.get("locked", "")
    if locked and req.specifier.contains(Version(locked), prereleases=True):
        raise click.ClickException(f"The lock already satisfies {requirement} ({name} {locked})")
    if not req.specifier.contains(Version(entry["version"]), prereleases=True):
        raise click.ClickException(
            f"The synced environment has {name} {entry['version']}, which does not satisfy {requirement}")
    return entry


def sync_candidate_env(
    *,
    uv_bin: Path,
    lock_dir: Path,
    candidate_wheel: Path,
    target_env: Path,
    base_env: Path = Path("/opt/livingproof"),
    runner=subprocess.run,
) -> dict[str, object]:
    """Sync candidate wheel against uv.lock into a separate target_env and return its record.

    target_env starts as a copy of base_env, so the livingproof project and anything else
    the image installed stay. The lock's image group is synced inexactly on top, with the
    candidate's own floors resolved by uv; base_env is never changed.
    """
    wheel_name, wheel_version, _, _ = parse_wheel_filename(candidate_wheel.name)
    candidate_pkg = _canonical(str(wheel_name))
    if target_env.exists():
        shutil.rmtree(target_env)
    shutil.copytree(base_env, target_env, symlinks=True)
    _relocate_scripts(target_env, base_env)
    base_pkgs = _list_livingproof_packages(base_env / "bin" / "python", runner=runner)
    locked = _locked_versions(lock_dir / "uv.lock")
    target_python = target_env / "bin" / "python"

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copy2(lock_dir / "pyproject.toml", work / "pyproject.toml")
        shutil.copy2(lock_dir / "uv.lock", work / "uv.lock")
        # uv lock invokes hatchling to read pyproject.toml metadata even with
        # --no-install-project; stub README.md/LICENSE and strip the custom build
        # hook so metadata resolution succeeds without a source checkout.
        (work / "README.md").touch()
        (work / "LICENSE").touch()
        extra_group = _prepare_temp_pyproject(work / "pyproject.toml", candidate_pkg, candidate_wheel)

        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(target_env)}
        if candidate_pkg != "livingproof":
            # Floor resolution: the candidate's requirements may need newer packages than
            # the lock pins, and uv moves only what they need.
            runner(
                [str(uv_bin), "lock", "--project", str(work), "--upgrade-package", candidate_pkg],
                check=True,
                env=env,
                stdout=subprocess.PIPE,
            )
        # --inexact keeps what the lock's image group does not name, the livingproof
        # project itself included; its entrypoint is the committed image's command.
        runner(
            [
                str(uv_bin), "sync", "--project", str(work),
                "--locked", "--inexact", "--no-install-project", "--only-group", "image",
                *(["--only-group", "system-test-candidate"] if extra_group else []),
            ],
            check=True,
            env=env,
            stdout=subprocess.PIPE,
        )
        if candidate_pkg == "livingproof":
            # With dependencies, so the candidate's own floors resolve (no --no-deps).
            runner(
                [str(uv_bin), "pip", "install", "--python", str(target_python), str(candidate_wheel)],
                check=True,
                env=env,
                stdout=subprocess.PIPE,
            )
        runner(
            [str(uv_bin), "pip", "check", "--python", str(target_python)],
            check=True,
            env=env,
            stdout=subprocess.PIPE,
        )
        lock_sha256 = hashlib.sha256((work / "uv.lock").read_bytes()).hexdigest()

    synced_pkgs = _list_livingproof_packages(target_python, runner=runner)
    installed = synced_pkgs.get(candidate_pkg)
    if candidate_pkg.startswith("livingproof") and (
        installed is None or Version(installed) != wheel_version
    ):
        raise click.ClickException(
            f"Candidate {candidate_pkg} {wheel_version} was not installed (found {installed!r})."
        )
    packages = [
        {
            "name": name,
            "version": ver,
            "locked": locked.get(name, ""),
            "source": "upgraded" if (name == candidate_pkg or base_pkgs.get(name) != ver) else "image",
        }
        for name, ver in sorted(synced_pkgs.items())
    ]
    return {
        "candidate": candidate_pkg,
        "verifier": synced_pkgs.get(VERIFIER, ""),
        "image_version": os.environ.get("LIVINGPROOF_IMAGE_VERSION", ""),
        "lock_sha256": lock_sha256,
        "packages": packages,
    }


@system_test.command("sync-candidate")
@click.option("--uv-bin", required=True, type=click.Path(path_type=Path))
@click.option("--lock-dir", required=True, type=click.Path(path_type=Path))
@click.option("--candidate-wheel", required=True, type=click.Path(path_type=Path))
@click.option("--target-env", required=True, type=click.Path(path_type=Path))
@click.option("--base-env", default=Path("/opt/livingproof"), type=click.Path(path_type=Path))
@click.option("--require-upgrade", "require_upgrade", multiple=True, metavar="REQUIREMENT",
              help="Fail unless the lock did not satisfy REQUIREMENT and the synced environment does.")
def sync_candidate_command(uv_bin, lock_dir, candidate_wheel, target_env, base_env, require_upgrade):
    """Sync a candidate wheel against uv.lock into a temporary environment and print its record JSON."""
    result = sync_candidate_env(
        uv_bin=uv_bin,
        lock_dir=lock_dir,
        candidate_wheel=candidate_wheel,
        target_env=target_env,
        base_env=base_env,
    )
    for requirement in require_upgrade:
        check_upgrade(result, requirement)
    click.echo(json.dumps(result))


if __name__ == "__main__":
    # The reusable system test runs this file from its own commit with the base image's
    # Python, so an image released before sync-candidate existed can still be synced.
    system_test()
