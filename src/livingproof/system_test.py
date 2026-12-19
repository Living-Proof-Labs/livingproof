# SPDX-License-Identifier: Apache-2.0
"""Decisions the reusable system test makes, so a CI wrapper only forwards its inputs."""
import base64
import hashlib
from importlib.metadata import PackageNotFoundError, entry_points, version
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

import click
from packaging.requirements import Requirement
from packaging.utils import parse_wheel_filename
from packaging.version import Version

SIM_GROUP = "livingproof.sims"
VERIFIER = "livingproof-verifier"
# The mock fixture runs three cases; each expects the verdict its evaluator is built to give.
MOCK_CASES = (("pass", "PASS"), ("fail", "FAIL"), ("advisory", "INCONCLUSIVE"))
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")
BASE_PYTHON = "/opt/livingproof/bin/python"
SYNCED_ENV = "/tmp/synced-env"
LOCAL_ARTIFACT_IMAGE = "ghcr.io/living-proof-labs/livingproof:0.0.0-amd64"
# The sync runs this file from the workflow's own commit, with the base image's Python, so an
# image released before sync-candidate existed can still take a candidate.
SYNC_SCRIPT = Path(__file__).resolve()
# main just before #376: its uv.lock pins livingproof-sim 5.0.0, below the 5.1.1 every image
# since then carries, so a candidate needing livingproof-sim>=5.1.1 must raise that floor.
RAISED_FLOOR_LOCK_REV = "db7e6417c8a344db13f5614963b84de774713840"
RAISED_FLOOR_REQUIREMENT = "livingproof-sim>=5.1.1"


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


def _source(name: str, version: str, locked: dict[str, str], candidate_pkg: str) -> str:
    """Say where a synced package came from, judged against the lock the sync started from.

    "lock" is the lock's own version, "upgraded" is any other version (the candidate, or a
    package uv moved to meet its floors), and "image" is a package the lock does not name,
    which the image keeps.
    """
    if name not in locked and name != candidate_pkg:
        return "image"
    return "lock" if locked.get(name) == version else "upgraded"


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
        _check_synced_env(
            uv_bin=uv_bin, target_python=target_python, env=env, runner=runner,
            work_lock=work / "uv.lock", candidate_pkg=candidate_pkg,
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
            "source": _source(name, ver, locked, candidate_pkg),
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


def _check_synced_env(*, uv_bin, target_python, env, runner, work_lock: Path,
                      candidate_pkg: str) -> None:
    """Check the synced environment, dropping image packages the lock does not name.

    --inexact keeps livingproof* packages the image installed that the lock does not name.
    When the lock is older than the image, such a package can require a newer version of a
    package the lock moved back (#444: evaluator-mcp needs results>=4.7.0, the older lock
    has 3.2.0). That package cannot work in the synced environment, so it is removed and the
    check runs again. Any other incompatibility still fails.
    """
    def check():
        return runner(
            [str(uv_bin), "pip", "check", "--python", str(target_python)],
            check=False, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )

    result = check()
    if result.returncode == 0:
        return
    output = result.stdout or ""
    resolved = _locked_versions(work_lock)
    installed = _list_livingproof_packages(target_python, runner=runner)
    stale = [
        name for name in installed
        if name not in resolved and name not in ("livingproof", candidate_pkg)
        and re.search(rf"The package `{re.escape(name)}` requires ", output)
    ]
    if not stale:
        raise subprocess.CalledProcessError(result.returncode, result.args, output=output)
    runner(
        [str(uv_bin), "pip", "uninstall", "--python", str(target_python), *stale],
        check=True, env=env, stdout=subprocess.PIPE,
    )
    runner(
        [str(uv_bin), "pip", "check", "--python", str(target_python)],
        check=True, env=env, stdout=subprocess.PIPE,
    )


def sync_docker_args(
    *, image: str, candidate_dir: Path, wheel_name: str, uv_bin: str, lock_dir: Path
) -> list[str]:
    """docker create/run arguments that sync a candidate wheel into SYNCED_ENV in image."""
    return [
        "-v", f"{candidate_dir.resolve()}:/mnt/candidate:ro",
        "-v", f"{uv_bin}:/tmp/uv:ro",
        "-v", f"{(lock_dir / 'pyproject.toml').resolve()}:/mnt/lock/pyproject.toml:ro",
        "-v", f"{(lock_dir / 'uv.lock').resolve()}:/mnt/lock/uv.lock:ro",
        "-v", f"{SYNC_SCRIPT}:/mnt/sync/livingproof_sync.py:ro",
        "--entrypoint", BASE_PYTHON, image,
        "-I", "/mnt/sync/livingproof_sync.py", "sync-candidate",
        "--uv-bin", "/tmp/uv",
        "--lock-dir", "/mnt/lock",
        "--candidate-wheel", f"/mnt/candidate/{wheel_name}",
        "--target-env", SYNCED_ENV,
    ]


def parse_sync_record(stdout: str) -> dict:
    """Parse the sync record (the command's last stdout line) and print it to the job log.

    The record stays in the log, not run.json: the results schema has no field for it yet.
    """
    lines = stdout.strip().splitlines()
    try:
        record = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        raise click.ClickException("The candidate sync printed no record")
    click.echo("Candidate sync record:\n" + json.dumps(record, indent=2, sort_keys=True), err=True)
    return record


def write_floor_candidate(out_dir: Path, requirement: str, version: str = "999.0.0") -> Path:
    """Write a stand-in livingproof-verifier wheel whose only requirement is requirement.

    It replaces the Verifier in the image group, so syncing it must resolve requirement.
    """
    dist, name = "livingproof_verifier", "livingproof-verifier"
    info = f"{dist}-{version}.dist-info"
    files = {
        f"{info}/METADATA": (
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
            f"Requires-Dist: {requirement}\n"
        ).encode(),
        f"{info}/WHEEL": (
            b"Wheel-Version: 1.0\nGenerator: livingproof-system-test\n"
            b"Root-Is-Purelib: true\nTag: py3-none-any\n"
        ),
    }
    record = []
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    out_dir.mkdir(parents=True, exist_ok=True)
    wheel = out_dir / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return wheel


def build_candidate_image(
    *,
    base_image: str,
    candidate_dir: Path,
    wheel_name: str,
    uv_bin: str,
    lock_dir: Path,
    container: str,
    target_image: str,
    runner=subprocess.run,
) -> dict:
    """Sync a candidate wheel with uv.lock inside base_image and commit it as target_image.

    Returns the sync record. The committed image runs the synced environment's command.
    """
    runner(["docker", "rm", "-f", container], check=False, capture_output=True)
    try:
        runner(
            [
                "docker", "create", "--name", container,
                *sync_docker_args(image=base_image, candidate_dir=candidate_dir,
                                  wheel_name=wheel_name, uv_bin=uv_bin, lock_dir=lock_dir),
            ],
            check=True,
        )
        result = runner(["docker", "start", "-a", container], check=True,
                        stdout=subprocess.PIPE, text=True)
        record = parse_sync_record(result.stdout)
        runner(
            [
                "docker", "commit",
                "--change", f'ENV PATH="{SYNCED_ENV}/bin:/usr/local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"',
                "--change", f'ENTRYPOINT ["{SYNCED_ENV}/bin/livingproof"]',
                "--change", 'CMD ["--help"]',
                container, target_image,
            ],
            check=True,
            capture_output=True,
        )
    finally:
        runner(["docker", "rm", "-f", container], check=False, capture_output=True)
    return record


def raised_floor_check(
    *,
    image: str,
    repo: Path,
    lock_rev: str = RAISED_FLOOR_LOCK_REV,
    requirement: str = RAISED_FLOOR_REQUIREMENT,
    work_dir: Path | None = None,
    uv_bin: str = "",
    runner=subprocess.run,
) -> dict:
    """Sync a candidate needing requirement against lock_rev's older lock in image.

    The image's sync-candidate command fails unless the lock did not satisfy requirement
    and the synced environment does, so this shows the sync raises a candidate's floor.
    """
    uv_bin = uv_bin or shutil.which("uv") or ""
    if not uv_bin:
        raise click.ClickException("uv is required on the host to sync candidate dependencies")
    with tempfile.TemporaryDirectory() as tmp:
        work = work_dir or Path(tmp)
        lock_dir = work / "lock"
        lock_dir.mkdir(parents=True, exist_ok=True)
        try:
            for name in ("pyproject.toml", "uv.lock"):
                res = runner(["git", "-C", str(repo), "show", f"{lock_rev}:{name}"],
                             check=True, capture_output=True, text=True)
                (lock_dir / name).write_text(res.stdout, encoding="utf-8")
            wheel = write_floor_candidate(work / "candidate", requirement)
            result = runner(
                [
                    "docker", "run", "--rm",
                    *sync_docker_args(image=image, candidate_dir=wheel.parent,
                                      wheel_name=wheel.name, uv_bin=uv_bin, lock_dir=lock_dir),
                    "--require-upgrade", requirement,
                ],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            raise click.ClickException(f"Raised-floor sync failed: {exc}")
        return parse_sync_record(result.stdout)


@system_test.command("build-candidate-image")
@click.option("--base-image", required=True)
@click.option("--candidate-dir", required=True, type=click.Path(path_type=Path))
@click.option("--wheel-name", required=True)
@click.option("--uv-bin", required=True)
@click.option("--lock-dir", required=True, type=click.Path(path_type=Path))
@click.option("--container", required=True)
@click.option("--target-image", required=True)
def build_candidate_image_command(base_image, candidate_dir, wheel_name, uv_bin, lock_dir,
                                  container, target_image):
    """Sync a candidate wheel in the base image, commit the image and print the sync record JSON."""
    try:
        record = build_candidate_image(
            base_image=base_image, candidate_dir=candidate_dir, wheel_name=wheel_name,
            uv_bin=uv_bin, lock_dir=lock_dir, container=container, target_image=target_image,
        )
    except subprocess.CalledProcessError as exc:
        raise click.ClickException(f"The candidate sync failed: {exc}")
    click.echo(json.dumps(record))


@system_test.command("raised-floor-check")
@click.option("--image", default=lambda: os.environ.get("IMAGE") or LOCAL_ARTIFACT_IMAGE,
              show_default="$IMAGE or the in-run image")
@click.option("--repo", default=Path(__file__).resolve().parents[2], type=click.Path(path_type=Path),
              show_default="this checkout", help="Git checkout that holds the older lock.")
@click.option("--lock-rev", default=RAISED_FLOOR_LOCK_REV, show_default=True)
@click.option("--requirement", default=RAISED_FLOOR_REQUIREMENT, show_default=True)
def raised_floor_check_command(image, repo, lock_rev, requirement):
    """Fail unless syncing a candidate against an older lock raises the lock's floor."""
    raised_floor_check(image=image, repo=repo, lock_rev=lock_rev, requirement=requirement)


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


def _load_image_overlay():
    if __package__:
        from . import image_overlay

        return image_overlay
    parent = str(Path(__file__).resolve().parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    import image_overlay

    return image_overlay


@system_test.command("overlay-image")
@click.option("--base-image", required=True, help="Released runtime image reference to extend.")
@click.option(
    "--wheel-dir",
    required=True,
    type=click.Path(path_type=Path),
    help="Directory holding candidate wheel(s) and SHA256SUMS.",
)
@click.option("--post-install", default="", help="Optional shell command run after wheel install.")
@click.option(
    "--writable-dirs",
    default="",
    help="Whitespace-separated literal absolute paths created with mode 1777.",
)
@click.option(
    "--env",
    "overlay_env",
    default="",
    help="Newline-separated KEY=VALUE variables set for post-install and committed image.",
)
@click.option("--target-image", default="", help="Optional Docker tag for the committed image.")
@click.option("--run-id", default=lambda: os.environ.get("GITHUB_RUN_ID", "local"))
@click.option("--run-attempt", default=lambda: os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
@click.option("--pip-check/--no-pip-check", default=True, show_default=True)
def overlay_image_command(
    base_image,
    wheel_dir,
    post_install,
    writable_dirs,
    overlay_env,
    target_image,
    run_id,
    run_attempt,
    pip_check,
):
    """Install verified wheels onto base-image with docker commit and print overlay JSON."""
    image_overlay = _load_image_overlay()
    try:
        env_vars = image_overlay.parse_env_vars(overlay_env)
        dirs = image_overlay.parse_writable_dirs(writable_dirs)
        info = image_overlay.overlay_image(
            base_image=base_image,
            wheel_dir=wheel_dir,
            post_install=post_install,
            writable_dirs=dirs,
            env_vars=env_vars,
            target_image=target_image,
            run_id=run_id,
            run_attempt=run_attempt,
            check_deps=pip_check,
        )
    except image_overlay.ImageOverlayError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(info))


if __name__ == "__main__":
    # The reusable system test runs this file from its own commit with the base image's
    # Python, so an image released before sync-candidate existed can still be synced.
    system_test()
