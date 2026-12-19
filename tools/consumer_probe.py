# SPDX-License-Identifier: Apache-2.0
"""Run inside clean consumers; the application checkout is never mounted."""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import subprocess


def run(args, expected=0):
    result = subprocess.run(args, cwd="/tmp", capture_output=True, text=True)
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result.stdout + result.stderr


def root_version():
    from livingproof.version import current_version
    from livingproof_common.versioning import read_provenance, PROVENANCE
    import livingproof
    identity, package, source = current_version()
    assert source == "recorded-build"
    saved = read_provenance(Path(livingproof.__file__).parent / PROVENANCE, "livingproof")
    assert saved and saved["identity"]["commit"]
    output = run(["livingproof", "--version"])
    assert f"livingproof, version {identity}\n" in output
    assert f"Package: {package}; identity source: recorded-build" in output
    return {"display_version": identity, "package_version": package,
            "identity_source": source, "provenance": saved}


def root_only():
    root_help = run(["livingproof", "--help"])
    assert "report" in root_help
    assert "verifier" in root_help
    assert "No packages are installed automatically" in run(
        ["livingproof", "report"], expected=1)
    assert "No packages are installed automatically" in run(
        ["livingproof", "verifier"], expected=1)


def probe(args):
    assert platform.machine() == os.environ["COMPATIBILITY_HOST_MACHINE"]
    root_identity = root_version()
    versions = {"livingproof-common": metadata.version("livingproof-common"), "livingproof": metadata.version("livingproof"), "click": metadata.version("click")}
    if args.mode == "root":
        versions["livingproof-reporter"] = metadata.version("livingproof-reporter")
        assert versions["livingproof-reporter"] == os.environ["EXPECTED_REPORTER_VERSION"]
        assert "Usage:" in run(["livingproof", "report", "--help"])
        # #444: the shared image carries livingproof-evaluator-mcp, so its command and the
        # ai-agent report view are available without installing anything.
        versions["livingproof-evaluator-mcp"] = metadata.version("livingproof-evaluator-mcp")
        run(["livingproof", "evaluator-mcp", "status"])
        views = {ep.name for ep in metadata.entry_points(group="livingproof.evaluator_views")}
        assert "ai-agent" in views, views
    if args.mode == "debian":
        root_only()
    if args.mode == "debian":
        assert __import__("livingproof").__file__.startswith("/usr/lib/python3/dist-packages/")
        run(["python3", "/lifecycle.py", "deb", "/test-plugin"])
    record = {"build_identity": root_identity, "os": platform.freedesktop_os_release(), "architecture": platform.machine(),
              "python": platform.python_version(), "execution": "native",
              "install_method": args.mode, "versions": versions, "outcome": "PASS",
              "evidence": os.environ.get("COMPATIBILITY_EVIDENCE", "local execution")}
    Path(args.output).write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["root", "debian"])
    parser.add_argument("output")
    probe(parser.parse_args())
