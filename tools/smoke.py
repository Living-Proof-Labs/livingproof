# SPDX-License-Identifier: Apache-2.0
"""Verify root wheel/source consumption and neutral plugin lifecycle outside the checkout."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import venv

from completion_probe import probe as completion_probe
from plugin_fixture import artifacts

ROOT = Path(__file__).resolve().parents[1]


def run(args, cwd, expected=0, env=None):
    result = subprocess.run([str(a) for a in args], cwd=cwd, env=env,
                            capture_output=True, text=True)
    if result.returncode != expected:
        raise RuntimeError(f"{args}: {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result.stdout + result.stderr


def smoke():
    from fetch_common import selection
    common_wheel = selection()["wheel"]
    distribution = Path(os.environ.get("LIVINGPROOF_DIST", ROOT / "dist"))
    wheels = list(distribution.glob("livingproof-*.whl"))
    assert len(wheels) == 1, "Build exactly one candidate wheel first"
    with tempfile.TemporaryDirectory(prefix="livingproof-installed-") as temporary:
        work = Path(temporary)
        venv.create(work / "env", with_pip=True)
        bin_dir = work / "env" / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / "python"
        command = bin_dir / "livingproof"
        run([python, "-m", "pip", "install", distribution / common_wheel, wheels[0]], work)
        version_env = {**os.environ, "PATH": str(bin_dir)}
        root_version = run([command, "--version"], work, env=version_env)
        assert root_version.startswith("livingproof, version ")
        assert "identity source: recorded-build" in root_version
        assert "report" in run([command], work)
        assert "verifier" in run([command], work)
        missing = run([command, "report", "--help"], work, 1)
        assert "same Python environment" in missing
        assert "livingproof plugins install livingproof-capability-report" in missing
        assert "No packages are installed automatically" in missing
        assert "--version" in run([command, "plugins", "install", "--help"], work)
        assert "livingproof-capability-report: not installed" in run(
            [command, "plugins", "status"], work)
        assert "not installed" in run(
            [command, "plugins", "status", "livingproof-capability-report"], work, 1)
        completion_setup = 'eval "$(livingproof completion bash)"'
        user_env = {**os.environ, "XDG_DATA_HOME": str(work / "user-data"),
                    "BASH_COMPLETION_USER_DIR": ""}
        run([command, "completion", "install"], work, env=user_env)
        registration = work / "user-data/bash-completion/completions/livingproof"
        assert registration.is_file()
        previous_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(bin_dir) + os.pathsep + previous_path
        completion_probe("absent", completion_setup)
        completion_probe("absent", f'source "{registration}"')
        run([command, "completion", "install", "--remove"], work, env=user_env)
        assert not registration.exists()
        for shell in ("bash", "zsh", "fish"):
            script = run([command], work, env={**os.environ,
                         "_LIVINGPROOF_COMPLETE": f"{shell}_source"})
            assert "livingproof" in script
        run([python, ROOT / 'tools/test_plugin_lifecycle.py', 'wheel',
             ROOT / 'artifacts/test-plugin'], work,
            env={**os.environ, 'PATH': str(bin_dir) + os.pathsep + previous_path})
        run([python, "-m", "pip", "install", "--no-index",
             artifacts(ROOT / "artifacts/test-plugin", "wheel")[0][1]], work)
        completion_probe("installed", completion_setup)
        run([python, "-m", "pip", "uninstall", "-y", artifacts(ROOT / "artifacts/test-plugin", "wheel")[0][0][0]], work)
        completion_probe("absent", completion_setup)
        sources = list(distribution.glob("livingproof-*.tar.gz"))
        assert len(sources) == 1, "Build exactly one source archive first"
        venv.create(work / "source-env", with_pip=True)
        source_bin = work / "source-env" / ("Scripts" if os.name == "nt" else "bin")
        run([source_bin / "python", "-m", "pip", "install", "--find-links", distribution,
             distribution / common_wheel, sources[0]], work)
        assert "report" in run([source_bin / "livingproof", "--help"], work)
        assert run([command, "--version"], work) == run(
            [source_bin / "livingproof", "--version"], work)
        if os.environ.get("SMOKE_RECORD"):
            record = json.loads(run([python, "-c",
                "import json,platform; from importlib.metadata import version; "
                "print(json.dumps({'os':platform.freedesktop_os_release(), "
                "'architecture':platform.machine(), 'python':platform.python_version(), "
                "'versions':{name:version(name) for name in "
                "('livingproof','livingproof-common')}}))"], work))
            record.update(outcome="PASS", execution="native", install_method="wheel-and-source",
                          evidence=os.environ.get("COMPATIBILITY_EVIDENCE", "local execution"))
            Path(os.environ["SMOKE_RECORD"]).write_text(json.dumps(record, indent=2) + "\n")
        run([python, "-m", "pip", "uninstall", "-y", "livingproof"], work)
        assert not (work / "env/share/bash-completion/completions/livingproof").exists()
        os.environ["PATH"] = previous_path
        print("PASS: root wheel/source, missing plugin, installed discovery and completion generation")


if __name__ == "__main__":
    smoke()
