# SPDX-License-Identifier: Apache-2.0
"""Pinned runtime dependencies must match the lock and the offline image wheels.

The runtime image installs with ``pip --no-index`` from ``dist/wheels``. That
directory may contain stale copies; ``tools/distributions.py`` then
stages locked root wheels on top. A ``pyproject.toml`` pin that ``uv.lock``
resolved differently, or that this staging leaves out, fails here.
"""
import hashlib
import importlib.util
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def _distributions():
    path = ROOT / "tools" / "distributions.py"
    spec = importlib.util.spec_from_file_location("distributions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def exact_runtime_pins(text):
    pins = {}
    for requirement in tomllib.loads(text)["project"]["dependencies"]:
        name, separator, version = requirement.partition("==")
        if separator != "==" or not name or not version or any(
                token in version for token in " ,;<>!"):
            continue
        pins[name] = version
    return pins


def resolved_versions(lock):
    return {package["name"]: package["version"]
            for package in lock["package"] if "version" in package}


def registry_names(lock):
    return {package["name"] for package in lock["package"]
            if "registry" in package.get("source", {})}


def test_pinned_runtime_dependencies_match_the_lock_and_image_wheels():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    pins = exact_runtime_pins((ROOT / "pyproject.toml").read_text())
    resolved = resolved_versions(lock)
    assert pins, "expected exact runtime pins in pyproject.toml"
    assert {name: resolved[name] for name in pins} == pins
    staged = {package["name"]: package["version"]
              for package in _distributions().registry_runtime_packages(lock)}
    registry_pins = {name: version for name, version in pins.items()
                     if name in registry_names(lock)}
    assert registry_pins.items() <= staged.items()
    assert staged["livingproof-capability-report"] == resolved["livingproof-capability-report"]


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
    assert any(r.startswith("livingproof-capability-report==")
               for r in project["dependency-groups"]["image"])
    assert not any("livingproof-capability-report" in r for r in project["project"]["dependencies"])
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    names = {p["name"] for p in _distributions().registry_runtime_packages(lock)}
    assert {"livingproof-capability-report", "jsonschema", "rpds-py", "defusedxml"} <= names
    assert "pytest" not in names and "colorama" not in names


def test_reporter_image_pin_uses_exact_pypi_distributions():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    name = "livingproof-capability-report"
    requirement, = [r for r in project["dependency-groups"]["image"] if r.startswith(name)]
    dep, operator, version = requirement.partition("==")
    assert dep == name and operator == "==" and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
    assert name not in project.get("tool", {}).get("uv", {}).get("sources", {})
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package, = [p for p in _distributions().registry_runtime_packages(lock) if p["name"] == name]
    assert package["version"] == version
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    wheel, = package["wheels"]
    for dist, suffix in ((wheel, "-py3-none-any.whl"), (package["sdist"], ".tar.gz")):
        url = urlsplit(dist["url"])
        expected = "livingproof_capability_report-" + version + suffix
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


def test_image_requirements_name_every_group_package_at_its_locked_version():
    """Common is declared in the image group but staged outside the registry closure (#176)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    requirements = dict(line.split("==", 1)
                        for line in _distributions().image_requirements(lock).splitlines())
    root, = [p for p in lock["package"] if p["name"] == "livingproof"]
    declared = {item["name"] for item in root["dev-dependencies"]["image"]}
    assert "livingproof-common" in declared
    assert set(requirements) <= declared
    for name, version in requirements.items():
        assert version in {p["version"] for p in lock["package"] if p["name"] == name}
    assert requirements["livingproof-common"] == next(
        p["version"] for p in lock["package"] if p["name"] == "livingproof-common")


def test_renovate_bumps_the_image_group_living_proof_packages_together():
    """Structural (#176): their exact pins lock each other, so a lone bump cannot resolve."""
    import json
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    names = {re.split(r"[=;<>! ]", requirement, maxsplit=1)[0]
             for requirement in project["dependency-groups"]["image"]}
    living_proof = {name for name in names if name.startswith("livingproof-")}
    assert len(living_proof) > 1
    rules = json.loads((ROOT / "renovate.json").read_text())["packageRules"]
    groups = [rule for rule in rules if rule.get("groupName")
              and living_proof <= set(rule.get("matchPackageNames", []))]
    assert len(groups) == 1 and groups[0]["matchManagers"] == ["pep621"]
