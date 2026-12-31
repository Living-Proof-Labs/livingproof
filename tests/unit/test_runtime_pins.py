# SPDX-License-Identifier: Apache-2.0
"""The offline image wheels and requirements follow uv.lock.

The runtime image installs with ``pip --no-index`` from ``dist/wheels``. That
directory may contain stale copies; ``tools/distributions.py`` then
stages locked root wheels on top. ``pyproject.toml`` declares ``>=`` floors (#218);
the exact versions come from ``uv.lock``.
"""
import hashlib
import importlib.util
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]


def _distributions():
    path = ROOT / "tools" / "distributions.py"
    spec = importlib.util.spec_from_file_location("distributions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_image_wheelhouse_replaces_stale_copies_with_locked_wheels(tmp_path):
    click = b"locked-click"
    packaging = b"locked-packaging"
    lock = {"package": [
        {"name": "livingproof", "dependencies": [
            {"name": "click"}, {"name": "packaging"}, {"name": "livingproof-common"}]},
        {"name": "click", "version": "8.5.0",
         "source": {"registry": "https://pypi.org/simple"},
         "wheels": [{"url": "https://example.invalid/click-8.5.0-py3-none-any.whl",
                     "hash": "sha256:" + hashlib.sha256(click).hexdigest()}]},
        {"name": "packaging", "version": "25.0",
         "source": {"registry": "https://pypi.org/simple"},
         "wheels": [{"url": "https://example.invalid/packaging-25.0-py3-none-any.whl",
                     "hash": "sha256:" + hashlib.sha256(packaging).hexdigest()}]},
        {"name": "livingproof-common", "version": "1.0.0",
         "source": {"url": "https://example.invalid/livingproof_common-1.0.0-py3-none-any.whl"},
         "wheels": [{"url": "https://example.invalid/livingproof_common-1.0.0-py3-none-any.whl",
                     "hash": "sha256:" + hashlib.sha256(b"common").hexdigest()}]},
    ]}
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "click-8.3.0-py3-none-any.whl").write_bytes(b"stale-click")
    (wheels / "jsonschema-4.25.1-py3-none-any.whl").write_bytes(b"unrelated-jsonschema")
    fetched = {}

    def fetch(url):
        fetched[url] = {"click-8.5.0-py3-none-any.whl": click,
                        "packaging-25.0-py3-none-any.whl": packaging}[url.rsplit("/", 1)[1]]
        return fetched[url]

    _distributions().stage_locked_runtime_wheels(lock, wheels, fetch)
    assert sorted(path.name for path in wheels.iterdir()) == [
        "click-8.5.0-py3-none-any.whl",
        "jsonschema-4.25.1-py3-none-any.whl",
        "packaging-25.0-py3-none-any.whl",
    ]
    assert (wheels / "click-8.5.0-py3-none-any.whl").read_bytes() == click
    assert (wheels / "jsonschema-4.25.1-py3-none-any.whl").read_bytes() == b"unrelated-jsonschema"
    assert set(fetched) == {
        "https://example.invalid/click-8.5.0-py3-none-any.whl",
        "https://example.invalid/packaging-25.0-py3-none-any.whl",
    }


def test_image_group_does_not_change_standalone_requirements():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert not any("livingproof-reporter" in r for r in project["project"]["dependencies"])
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    names = {p["name"] for p in _distributions().registry_runtime_packages(lock)}
    assert {"livingproof-reporter", "jsonschema", "rpds-py"} <= names
    assert "pytest" not in names and "colorama" not in names


def test_reporter_image_pin_uses_exact_pypi_distributions():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    name = "livingproof-reporter"
    assert name not in project.get("tool", {}).get("uv", {}).get("sources", {})
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package, = [p for p in _distributions().registry_runtime_packages(lock) if p["name"] == name]
    version = package["version"]
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    wheel, = package["wheels"]
    for dist, suffix in ((wheel, "-py3-none-any.whl"), (package["sdist"], ".tar.gz")):
        url = urlsplit(dist["url"])
        expected = "livingproof_reporter-" + version + suffix
        assert (url.scheme, url.netloc) == ("https", "files.pythonhosted.org")
        assert url.path.startswith("/packages/") and url.path.rsplit("/", 1)[-1] == expected
        assert not url.query and not url.fragment
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", dist["hash"])


def test_forked_lock_stages_the_version_each_dependency_names(tmp_path):
    """A marker-forked lock lists one name twice; the image gets the version its users name.

    The verifier group entry is marked for Python 3.12, so uv locks pyyaml twice
    (6.0.3 below 3.12 for the docs tools, 6.0.4 for the verifier). Staging must follow
    the dependency's own version, not whichever entry happens to come last.
    """
    old, new = b"pyyaml-6.0.3", b"pyyaml-6.0.4"

    def wheel(name, version, content):
        return {"url": f"https://example.invalid/{name}-{version}-py3-none-any.whl",
                "hash": "sha256:" + hashlib.sha256(content).hexdigest()}

    lock = {"package": [
        {"name": "livingproof", "dependencies": [],
         "dev-dependencies": {"image": [{"name": "plugin"}]}},
        {"name": "plugin", "version": "1.0.0",
         "source": {"registry": "https://pypi.org/simple"},
         "dependencies": [{"name": "pyyaml", "version": "6.0.4",
                           "source": {"registry": "https://pypi.org/simple"}}],
         "wheels": [wheel("plugin", "1.0.0", b"plugin")]},
        {"name": "pyyaml", "version": "6.0.4",
         "source": {"registry": "https://pypi.org/simple"},
         "wheels": [wheel("pyyaml", "6.0.4", new)]},
        {"name": "pyyaml", "version": "6.0.3",
         "source": {"registry": "https://pypi.org/simple"},
         "wheels": [wheel("pyyaml", "6.0.3", old)]},
    ]}
    staged = {p["name"]: p["version"] for p in _distributions().registry_runtime_packages(lock)}
    assert staged == {"plugin": "1.0.0", "pyyaml": "6.0.4"}

    contents = {"plugin-1.0.0-py3-none-any.whl": b"plugin",
                "pyyaml-6.0.4-py3-none-any.whl": new, "pyyaml-6.0.3-py3-none-any.whl": old}
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _distributions().stage_locked_runtime_wheels(
        lock, wheels, lambda url: contents[url.rsplit("/", 1)[1]])
    assert sorted(path.name for path in wheels.iterdir()) == [
        "plugin-1.0.0-py3-none-any.whl", "pyyaml-6.0.4-py3-none-any.whl"]


def test_closure_includes_the_dependencies_of_requested_extras():
    """mujoco needs etils[epath]; the offline install fails unless epath's fsspec is staged."""
    lock = {"package": [
        {"name": "livingproof", "dependencies": [],
         "dev-dependencies": {"image": [{"name": "engine"}]}},
        {"name": "engine", "version": "1.0.0", "source": {"registry": "https://pypi.org/simple"},
         "dependencies": [{"name": "etils"}, {"name": "etils", "extra": ["epath"]}]},
        {"name": "etils", "version": "1.15.0", "source": {"registry": "https://pypi.org/simple"},
         "optional-dependencies": {"epath": [{"name": "fsspec"}],
                                   "unused": [{"name": "never"}]}},
        {"name": "fsspec", "version": "2026.9.0",
         "source": {"registry": "https://pypi.org/simple"}},
        {"name": "never", "version": "1.0.0", "source": {"registry": "https://pypi.org/simple"}},
    ]}
    staged = {p["name"] for p in _distributions().registry_runtime_packages(lock)}
    assert staged == {"engine", "etils", "fsspec"}


def test_percent_encoded_local_version_is_staged_under_its_wheel_name(tmp_path):
    """PyTorch's CPU index encodes ``+cpu`` as ``%2B``. The staged file must be a wheel name."""
    content = b"cpu-torch"
    filename = "torch-2.15.0+cpu-py3-none-any.whl"
    encoded = filename.replace("+", "%2B")
    url = f"https://download.pytorch.org/whl/cpu/{encoded}"
    lock = {"package": [
        {"name": "livingproof", "dependencies": [],
         "dev-dependencies": {"image": [{"name": "torch"}]}},
        {"name": "torch", "version": "2.15.0+cpu",
         "source": {"registry": "https://download.pytorch.org/whl/cpu"},
         "wheels": [{"url": url, "hash": "sha256:" + hashlib.sha256(content).hexdigest()}]},
    ]}
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _distributions().stage_locked_runtime_wheels(lock, wheels, lambda fetched: content)
    assert [path.name for path in wheels.iterdir()] == [filename]


def _shipped(lock):
    """Image requirements as {name: exact version}."""
    shipped = {}
    for line in _distributions().image_requirements(lock).splitlines():
        requirement = Requirement(line)
        (pin,) = requirement.specifier
        assert pin.operator == "==", line
        shipped[requirement.name] = pin.version
    return shipped


def test_image_requirements_keep_the_extras_the_image_group_requests():
    """An extra in the image group must reach the offline install, or its dependencies
    are staged but never installed (sim-mujoco[media] needs PyAV for the trial video)."""
    lock = {"package": [
        {"name": "livingproof", "dev-dependencies": {"image": [
            {"name": "plain"},
            {"name": "withextra", "extra": ["media", "cli"]},
        ]}},
        {"name": "plain", "version": "1.0.0"},
        {"name": "withextra", "version": "6.1.0"},
    ]}
    assert _distributions().image_requirements(lock) == (
        "plain==1.0.0\nwithextra[cli,media]==6.1.0\n")


def test_the_image_installs_sim_mujoco_with_its_media_extra():
    """The image records trial video by default, so sim-mujoco ships with [media] and PyAV."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    lines = _distributions().image_requirements(lock).splitlines()
    (mujoco,) = [Requirement(line) for line in lines if line.startswith("livingproof-sim-mujoco")]
    assert mujoco.extras == {"media"}
    staged = {package["name"] for package in _distributions().registry_runtime_packages(lock)}
    assert "av" in staged


def test_image_requirements_name_every_group_package_at_its_locked_version():
    """Common is declared in the image group but staged outside the registry closure (#176)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    requirements = _shipped(lock)
    root, = [p for p in lock["package"] if p["name"] == "livingproof"]
    declared = {item["name"] for item in root["dev-dependencies"]["image"]}
    assert "livingproof-common" in declared
    assert set(requirements) <= declared
    for name, version in requirements.items():
        assert version in {p["version"] for p in lock["package"] if p["name"] == name}
    assert requirements["livingproof-common"] == next(
        p["version"] for p in lock["package"] if p["name"] == "livingproof-common")


def test_image_group_ships_robot_and_sim_at_locked_versions():
    """The runtime image group includes the robot and sim contract plugins (#265).

    Names and versions are read from the lock. Removing either package from the
    image group and re-locking drops it from image requirements.
    """
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    declared = {Requirement(line).name for line in project["dependency-groups"]["image"]}
    root, = [package for package in lock["package"] if package["name"] == "livingproof"]
    locked_group = {item["name"] for item in root["dev-dependencies"]["image"]}
    requirements = _shipped(lock)
    for name in ("livingproof-robot", "livingproof-sim"):
        assert name in declared
        assert name in locked_group
        versions = {package["version"] for package in lock["package"] if package["name"] == name}
        assert len(versions) == 1, name
        assert requirements[name] == versions.pop()


# Verifier 10 writes the older results layout. The image must keep the floors that
# produce runs/<id>/run.json (#261). Results, the GitHub Actions adapter, robot,
# evaluator, reporter, and the evaluator run and scenario plugins use the same guard.
# livingproof-results-github-actions 2.0.8 is the release that retries the artifact
# zip download. The floor is that release, not an exact pin.
# livingproof-verifier 11.3.2 builds on 11.3.0, the first release with `--sim`, and checks the
# trial name before the simulator sees it. It needs
# livingproof-sim 1.2.1 (the `livingproof.sims` entry points and `load_sim`) and
# livingproof-results 2.6.0 (`provenance.simulator`). Older ones fail with
# `ImportError: SimInfo` (#294).
# The closed-loop trial (livingproof-verifier#42) needs verifier >=11.5.0.
# livingproof-verifier 18.0.0 is the first to read livingproof-verifier-config/2.0.0 and to refuse
# 1.0.0 and trial.evidence_manifest (verifier#89). The system-test fixture config and the image
# probes are 2.0.0 configs, so an older verifier refuses them (tests/image, the integration run).
# livingproof-sim 1.5.0 stays the declared floor: no code in this image needs a newer one.
# Its stop contract was removed in livingproof-sim 5, where a runner ends a trial with
# EndTrial; livingproof-sim-mujoco 9.1.0 requires livingproof-sim>=5.0.0, so the lock
# resolves 5.x. The floor is that minimum, not an exact pin.
# livingproof-sim-mujoco 5.1.0 registers `mujoco` in livingproof.sims. The image
# declaration is >=5.1.0 with no upper cap. The floor checked here is 5.1.0, not an exact pin. 5.x replaced the 3.x simulator
# that this image used to ship (robot, media and torch code removed in sim-mujoco 4).
# livingproof-unitree-g1 5.6.17 is the first release that bundles its checksum-verified model
# and policy assets in the wheel and prepares them offline without --fetch (livingproof-unitree-g1#291).
# The floor is 5.6.17, not an exact pin.
# livingproof-unitree-go1 4.6.14 is the first release that bundles its checksum-verified assets
# in the wheel and prepares them offline without network calls (livingproof-unitree-go1#283, #285).
# The floor is 4.6.14, not an exact pin.
# livingproof-booster-t1 4.6.12 is the first release that bundles its checksum-verified assets
# in the wheel and prepares them offline without --fetch or --group (livingproof-booster-t1#280,
# #284). The floor is 4.6.12, not an exact pin.
# Go1 and T1 ship in the image so release qualification runs them from a released image with no
# per-run package overrides (release-qualification#19).
# livingproof-worlds 2.2.0 is the first release on PyPI: the world catalog as a package, read
# offline by id and version. Verifier 20.7 and evaluator-scenario 2.2 resolve a world reference
# through it, so it ships in the image and a repository does not install it itself (worlds#89).
# livingproof-scenario-parameters 5.4.0 is the first release that carries all four round-trip
# scenarios (walk-hallway-turn-return, walk-hallway-backward-return, walk-corner-turn-return and
# walk-corner-backward-return). evaluator-scenario reads them from the installed package when a
# trial names no specs root, and it only requires scenario-parameters>=5.0.0, so the image
# declares it directly (#455). The floor is 5.4.0, not an exact pin.
# livingproof-health 1.7.0 adds /sim/observation and /robot/observation MCAP adapters and relaxes
# mcap/zstandard pins to coexist with the image (#152). livingproof-evaluator-health 2.1.1 reads
# current single-trial manifests, writes result.json/health.json/health.md into {result_dir}, and
# aligns health.json with livingproof-reporter 5.15.0 (#309, #316). 2.1.3 is the first release
# whose wheel ships livingproof-evaluator.json, so livingproof-verifier can resolve
# {"package": "livingproof-evaluator-health", "version": ...}; the 2.1.1 and 2.1.2 wheels omit it
# (#309, evaluator-health#317). livingproof-verifier 20.18.3
# records grading: none advisory evaluators with participation: advisory (#160), and
# livingproof-reporter 5.15.0 renders the advisory Health evaluator panel (#198, #199). (#494)
IMAGE_FLOORS = {
    "livingproof-verifier": "20.18.3",
    "livingproof-results": "2.6.0",
    "livingproof-sim": "1.5.0",
    "livingproof-sim-mujoco": "5.1.0",
    "livingproof-unitree-g1": "5.6.17",
    "livingproof-unitree-go1": "4.6.14",
    "livingproof-booster-t1": "4.6.12",
    "livingproof-worlds": "2.2.0",
    "livingproof-scenario-parameters": "5.4.0",
    "livingproof-results-github-actions": "2.0.8",
    "livingproof-evaluator": "4.2.0",
    "livingproof-evaluator-run": "1.16.5",
    "livingproof-evaluator-scenario": "1.15.6",
    "livingproof-health": "1.7.0",
    "livingproof-evaluator-health": "2.1.3",
    "livingproof-reporter": "5.15.0",
    "livingproof-robot": "1.4.1",
}


def _minimum_pin(specifier):
    """Highest >= or == bound: the oldest release that pin can still select."""
    bounds = [Version(spec.version) for spec in specifier if spec.operator in {">=", "=="}]
    assert bounds, f"{specifier} does not set a >= or == floor"
    return max(bounds)


def test_image_lock_and_pins_meet_floors():
    """Fail when the image group would ship an older pinned wheel.

    The published image installs the locked wheels named by these pins. Lowering
    a pyproject floor below its minimum, or locking a wheel below that floor,
    fails this test. Each floor is a minimum, not an exact pin.
    """
    for name in (
        "livingproof-reporter",
        "livingproof-evaluator-run",
        "livingproof-evaluator-scenario",
        "livingproof-health",
        "livingproof-evaluator-health",
        "livingproof-robot",
        "livingproof-unitree-g1",
        "livingproof-unitree-go1",
        "livingproof-booster-t1",
        "livingproof-sim-mujoco",
        "livingproof-worlds",
        "livingproof-scenario-parameters",
    ):
        assert name in IMAGE_FLOORS
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    declared = {Requirement(line).name: Requirement(line)
                for line in project["dependency-groups"]["image"]}
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    root, = [package for package in lock["package"] if package["name"] == "livingproof"]
    locked_specifiers = {item["name"]: item["specifier"]
                         for item in root["metadata"]["requires-dev"]["image"]}
    shipped = _shipped(lock)
    for name, floor in IMAGE_FLOORS.items():
        required = Version(floor)
        pin = declared[name]
        assert _minimum_pin(pin.specifier) >= required, (
            f"{name} image pin {pin.specifier} is below {floor}")
        assert _minimum_pin(Requirement(name + locked_specifiers[name]).specifier) >= required, (
            f"{name} lock pin {locked_specifiers[name]} is below {floor}")
        versions = [Version(package["version"]) for package in lock["package"]
                    if package["name"] == name]
        assert versions and all(version >= required for version in versions), (
            f"{name} lock would ship {[str(version) for version in versions]}, "
            f"older than {floor}")
        assert Version(shipped[name]) >= required, (
            f"image requirements would install {name}=={shipped.get(name)}, older than {floor}")


def test_renovate_uses_the_shared_image_batch():
    """Only the default runtime regex pin leaves the shared batch."""
    import json

    config = json.loads((ROOT / "renovate.json").read_text())
    preset, = config["extends"]
    assert re.fullmatch(
        r"github>Living-Proof-Labs/collaboration-guidelines:renovate-batching/image#v\d+\.\d+\.\d+",
        preset,
    )
    assert "pep621" in config["enabledManagers"]
    batching = {"schedule", "groupName", "groupSlug", "updateNotScheduled"}
    assert not batching.intersection(config)
    (exception,) = [rule for rule in config["packageRules"] if batching.intersection(rule)]
    assert exception["matchManagers"] == ["custom.regex"]
    assert exception["matchFileNames"] == [".github/actions/system-test/system_test.py"]
    assert exception["matchDatasources"] == ["docker"]
    assert exception["matchPackageNames"] == ["ghcr.io/living-proof-labs/livingproof"]
    assert exception["groupName"] != "Living Proof Labs internal updates"
    assert exception["groupSlug"] != "living-proof-labs-internal"
    assert exception["schedule"] == ["at any time"]
    assert exception["automerge"] is False
    assert "updateNotScheduled" not in exception


def test_python_version_matches_image_group_markers():
    """Local uv runs must select the Python version targeted by the image group (#264)."""
    python_version_file = ROOT / ".python-version"
    assert python_version_file.is_file(), ".python-version is missing"
    python_version = python_version_file.read_text().strip()
    assert re.fullmatch(r"\d+\.\d+", python_version), (
        f".python-version must be a major.minor version, got {python_version!r}"
    )
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    marked = [Requirement(line) for line in project["dependency-groups"]["image"]
              if Requirement(line).marker is not None]
    assert marked, "expected python_version markers in [dependency-groups].image"
    for req in marked:
        assert req.marker.evaluate({"python_version": python_version}), (
            f".python-version {python_version!r} disagrees with image group marker {req.marker}"
        )


def test_image_stages_evaluator_mcp_at_its_locked_version():
    """#444: the shared image installs livingproof-evaluator-mcp at its locked version."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    distributions = _distributions()
    staged = {p["name"]: p for p in distributions.registry_runtime_packages(lock)}
    assert "livingproof-evaluator-mcp" in staged
    package = staged["livingproof-evaluator-mcp"]
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    requirements = distributions.image_requirements(lock).split()
    assert f"livingproof-evaluator-mcp=={package['version']}" in requirements


def test_image_stages_health_packages_at_their_locked_version():
    """#494: the shared image installs both Health packages from PyPI at their locked versions."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    distributions = _distributions()
    staged = {p["name"]: p for p in distributions.registry_runtime_packages(lock)}
    requirements = distributions.image_requirements(lock).split()
    for name in ("livingproof-health", "livingproof-evaluator-health"):
        assert name in staged
        package = staged[name]
        assert package["source"] == {"registry": "https://pypi.org/simple"}
        assert f"{name}=={package['version']}" in requirements
        wheel, = package["wheels"]
        for dist in (wheel, package["sdist"]):
            url = urlsplit(dist["url"])
            assert (url.scheme, url.netloc) == ("https", "files.pythonhosted.org")
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", dist["hash"])


def _dockerfile_stages():
    dockerfile = (ROOT / "Dockerfile").read_text()
    stages = {}
    current = None
    buf = ""
    for raw in dockerfile.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        logical = (buf + stripped).strip()
        buf = ""
        match = re.match(r"^FROM\s+\S+\s+AS\s+(\S+)$", logical, re.IGNORECASE)
        if match:
            current = match.group(1)
            stages.setdefault(current, [])
            continue
        if current is not None:
            stages[current].extend(part.strip() for part in logical.split("&&"))
    return stages


def test_dockerfile_prepares_g1_without_fetch():
    """livingproof-unitree-g1>=5.6.17 bundles assets offline; image builds must not pass --fetch."""
    stages = _dockerfile_stages()
    for stage in ("runtime", "development"):
        g1_cmds = [cmd for cmd in stages.get(stage, []) if "lpl_g1.runtime" in cmd]
        assert len(g1_cmds) == 1, (stage, g1_cmds)
        assert not re.search(r"(?:^|\s)--fetch(?:=|\s|$)", g1_cmds[0]), (stage, g1_cmds[0])


def test_dockerfile_prepares_go1_without_fetch():
    """livingproof-unitree-go1>=4.6.14 bundles assets offline; prepare Go1 without --fetch."""
    stages = _dockerfile_stages()
    for stage in ("runtime", "development"):
        go1_cmds = [cmd for cmd in stages.get(stage, []) if "lpl_go1.prepare" in cmd]
        assert len(go1_cmds) == 1, (stage, go1_cmds)
        assert "LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1" in go1_cmds[0]
        assert not re.search(r"(?:^|\s)--fetch(?:=|\s|$)", go1_cmds[0]), (stage, go1_cmds[0])


def test_dockerfile_prepares_t1_without_fetch():
    """livingproof-booster-t1>=4.6.12 bundles assets offline; prepare T1 without --fetch/--group."""
    stages = _dockerfile_stages()
    for stage in ("runtime", "development"):
        t1_cmds = [cmd for cmd in stages.get(stage, []) if "lpl_t1.runtime" in cmd]
        assert len(t1_cmds) == 1, (stage, t1_cmds)
        assert "/opt/livingproof-robots/booster-t1" in t1_cmds[0]
        assert not re.search(r"(?:^|\s)--fetch(?:=|\s|$)", t1_cmds[0]), (stage, t1_cmds[0])
        assert not re.search(r"(?:^|\s)--group(?:=|\s|$)", t1_cmds[0]), (stage, t1_cmds[0])
