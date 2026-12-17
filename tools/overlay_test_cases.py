#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build and verify T1, G1, Go1, and Run Integrity wheel-overlay test cases."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

KEEP_PACKAGES = (
    "livingproof",
    "livingproof-verifier",
    "livingproof-robot",
    "livingproof-sim",
    "livingproof-sim-mujoco",
    "livingproof-unitree-g1",
)

CASE_PACKAGE = {
    "t1": "livingproof-booster-t1",
    "g1": "livingproof-unitree-g1",
    "go1": "livingproof-unitree-go1",
    "run-integrity": "livingproof-evaluator-run",
}


def _record_line(path: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{path},sha256={digest},{len(data)}"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_wheel(
    out_dir: Path,
    *,
    dist_name: str,
    version: str,
    requires: tuple[str, ...],
    extra_files: dict[str, bytes],
    with_sdist: bool = False,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    norm_dist = dist_name.replace("-", "_")
    info = f"{norm_dist}-{version}.dist-info"
    meta_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
        *(f"Requires-Dist: {req}" for req in requires),
    ]
    files = dict(extra_files)
    files[f"{info}/METADATA"] = ("\n".join(meta_lines) + "\n").encode()
    files[f"{info}/WHEEL"] = (
        b"Wheel-Version: 1.0\n"
        b"Generator: livingproof-overlay-test\n"
        b"Root-Is-Purelib: true\n"
        b"Tag: py3-none-any\n"
    )
    record = [_record_line(name, content) for name, content in sorted(files.items())]
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()

    wheel_path = out_dir / f"{norm_dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w") as zf:
        for name, content in sorted(files.items()):
            zf.writestr(name, content)

    artifacts = [wheel_path]
    if with_sdist:
        sdist_path = out_dir / f"{norm_dist}-{version}.tar.gz"
        with tarfile.open(sdist_path, "w:gz") as tf:
            pkg_info = f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n".encode()
            entry = tarfile.TarInfo(f"{norm_dist}-{version}/PKG-INFO")
            entry.size = len(pkg_info)
            import io

            tf.addfile(entry, io.BytesIO(pkg_info))
        artifacts.append(sdist_path)

    sums = "".join(f"{_sha256_file(path)}  {path.name}\n" for path in artifacts)
    (out_dir / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return wheel_path


def _runtime_root_init(env_name: str) -> bytes:
    return (
        "import os\n"
        "from pathlib import Path\n"
        "_BUNDLED = Path(__file__).resolve().parent / '_runtime_data'\n"
        f"_ENV = {env_name!r}\n"
        "def _runtime_root():\n"
        "    configured = os.environ.get(_ENV)\n"
        "    if configured is None:\n"
        "        return _BUNDLED\n"
        "    root = Path(configured)\n"
        "    if not root.is_absolute() or not root.is_dir():\n"
        "        raise RuntimeError(f'{_ENV} must name an absolute, prepared runtime directory')\n"
        "    for asset in _BUNDLED.rglob('*'):\n"
        "        if asset.is_file():\n"
        "            cand = root / asset.relative_to(_BUNDLED)\n"
        "            if not cand.is_file() or cand.read_bytes() != asset.read_bytes():\n"
        "                raise RuntimeError(f'{root}: missing or mismatched asset {cand.name}')\n"
        "    return root.resolve()\n"
        "VERSION = '99.0.0'\n"
        "ROOT = _runtime_root()\n"
    ).encode()


def prepare_cases(work_dir: Path) -> dict[str, Path]:
    """Write T1, G1, Go1, and Run Integrity offline wheel directories under ``work_dir``."""
    work_dir.mkdir(parents=True, exist_ok=True)
    robot_reqs = ("numpy>=2.5.4", "livingproof-robot>=2.0.0", "onnxruntime>=1.31.1")

    t1_dir = work_dir / "t1"
    _write_wheel(
        t1_dir,
        dist_name="livingproof-booster-t1",
        version="99.0.0",
        requires=robot_reqs,
        extra_files={
            "lpl_t1/__init__.py": _runtime_root_init("LIVINGPROOF_BOOSTER_T1_ROOT"),
            "lpl_t1/_runtime_data/manifest.json": b'{"groups":["playground","menagerie"]}',
            "lpl_t1/runtime.py": (
                "import argparse, json\n"
                "from pathlib import Path\n"
                "p = argparse.ArgumentParser()\n"
                "p.add_argument('dest', type=Path)\n"
                "p.add_argument('--fetch', action='store_true')\n"
                "p.add_argument('--group', action='append', default=[])\n"
                "a = p.parse_args()\n"
                "a.dest.mkdir(parents=True, exist_ok=False)\n"
                "(a.dest / 'manifest.json').write_text("
                "json.dumps({'groups': a.group}, separators=(',', ':')))\n"
            ).encode(),
        },
    )

    g1_dir = work_dir / "g1"
    _write_wheel(
        g1_dir,
        dist_name="livingproof-unitree-g1",
        version="99.0.0",
        requires=robot_reqs,
        extra_files={
            "lpl_g1/__init__.py": _runtime_root_init("LIVINGPROOF_UNITREE_G1_ROOT"),
            "lpl_g1/_runtime_data/overlay-marker.json": b'{"source": "g1-overlay"}\n',
        },
    )

    go1_dir = work_dir / "go1"
    _write_wheel(
        go1_dir,
        dist_name="livingproof-unitree-go1",
        version="99.0.0",
        requires=robot_reqs,
        extra_files={
            "lpl_go1/__init__.py": b"VERSION = '99.0.0'\n",
            "lpl_go1/prepare.py": (
                "import json, os\n"
                "from pathlib import Path\n"
                "root = Path(os.environ['LIVINGPROOF_GO1_DATA_ROOT'])\n"
                "root.mkdir(parents=True, exist_ok=True)\n"
                "(root / 'pins.json').write_text(json.dumps({'root': str(root)}))\n"
            ).encode(),
        },
    )

    run_dir = work_dir / "run-integrity"
    _write_wheel(
        run_dir,
        dist_name="livingproof-evaluator-run",
        version="99.0.0",
        requires=("mcap>=1.6.0",),
        extra_files={
            "livingproof_evaluator_run/__init__.py": b"VERSION = '99.0.0'\n",
        },
        with_sdist=True,
    )

    return {
        "t1": t1_dir,
        "g1": g1_dir,
        "go1": go1_dir,
        "run-integrity": run_dir,
    }


def _image_versions(image: str, packages: tuple[str, ...]) -> dict[str, str]:
    code = (
        "import importlib.metadata as m, json, sys\n"
        "out = {}\n"
        "for name in sys.argv[1:]:\n"
        "    try:\n"
        "        out[name] = m.version(name)\n"
        "    except m.PackageNotFoundError:\n"
        "        out[name] = ''\n"
        "print(json.dumps(out))\n"
    )
    res = subprocess.run(
        [
            "docker", "run", "--rm", "--network", "none",
            "--entrypoint", "/opt/livingproof/bin/python",
            image, "-c", code, *packages,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(res.stdout)


def verify_case(case: str, *, image: str, base_image: str) -> None:
    """Verify overlaid ``image`` as an unprivileged user offline."""
    if case not in CASE_PACKAGE:
        raise ValueError(f"Unknown overlay case: {case!r}")

    base_inspect = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Config}}", base_image],
        check=True,
        capture_output=True,
        text=True,
    )
    base_cfg = json.loads(base_inspect.stdout)
    inspect = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Config}}", image],
        check=True,
        capture_output=True,
        text=True,
    )
    cfg = json.loads(inspect.stdout)
    assert cfg["Entrypoint"] == ["livingproof"], cfg["Entrypoint"]
    assert cfg["Cmd"] == ["--help"], cfg["Cmd"]
    assert cfg.get("User", "") == base_cfg.get("User", ""), (cfg.get("User"), base_cfg.get("User"))

    subprocess.run(["livingproof", "--help"], check=True, stdout=subprocess.DEVNULL)

    uid_gid = f"{os.getuid()}:{os.getgid()}"
    target_pkg = CASE_PACKAGE[case]
    kept = tuple(pkg for pkg in KEEP_PACKAGES if pkg != target_pkg)
    base_versions = _image_versions(base_image, kept)
    overlaid_versions = _image_versions(image, (*kept, target_pkg))
    for pkg in kept:
        assert overlaid_versions[pkg] == base_versions[pkg], (
            f"{pkg} changed from {base_versions[pkg]!r} to {overlaid_versions[pkg]!r}"
        )
    assert overlaid_versions[target_pkg] == "99.0.0", overlaid_versions

    probe = (
        "import importlib.metadata as meta, json, os, tempfile\n"
        "from pathlib import Path\n"
        f"case = {case!r}\n"
        f"target_pkg = {target_pkg!r}\n"
        "assert meta.version(target_pkg) == '99.0.0'\n"
        "if case == 't1':\n"
        "    import lpl_t1\n"
        "    assert os.environ['LIVINGPROOF_BOOSTER_T1_ROOT'] == '/opt/livingproof-booster-t1'\n"
        "    assert lpl_t1.ROOT == Path('/opt/livingproof-booster-t1'), lpl_t1.ROOT\n"
        "    data = json.loads(Path('/opt/livingproof-booster-t1/manifest.json').read_text())\n"
        "    assert data == {'groups': ['playground', 'menagerie']}, data\n"
        "    cache = Path('/opt/livingproof-booster-t1/.cache/t1-model')\n"
        "elif case == 'g1':\n"
        "    import lpl_g1\n"
        "    assert os.environ['LIVINGPROOF_UNITREE_G1_ROOT'] == '/opt/livingproof-g1'\n"
        "    assert lpl_g1.ROOT == Path('/opt/livingproof-g1'), lpl_g1.ROOT\n"
        "    data = json.loads(Path('/opt/livingproof-g1/overlay-marker.json').read_text())\n"
        "    assert data == {'source': 'g1-overlay'}, data\n"
        "    cache = Path('/opt/livingproof-g1/.cache/g1-model')\n"
        "elif case == 'go1':\n"
        "    import lpl_go1\n"
        "    assert lpl_go1.VERSION == '99.0.0'\n"
        "    assert os.environ['LIVINGPROOF_GO1_DATA_ROOT'] == '/opt/livingproof-go1'\n"
        "    data = json.loads(Path('/opt/livingproof-go1/pins.json').read_text())\n"
        "    assert data == {'root': '/opt/livingproof-go1'}, data\n"
        "    cache = Path('/opt/livingproof-go1/.cache/go1-model')\n"
        "else:\n"
        "    import livingproof_evaluator_run\n"
        "    assert livingproof_evaluator_run.VERSION == '99.0.0'\n"
        "    assert Path('/tmp/run-integrity-post-install-ok').is_file()\n"
        "    cache = None\n"
        "if cache is not None:\n"
        "    assert cache.is_dir(), cache\n"
        "    fd, name = tempfile.mkstemp(dir=cache)\n"
        "    os.close(fd)\n"
        "    os.unlink(name)\n"
    )
    subprocess.run(
        [
            "docker", "run", "--rm", "--network", "none",
            "--user", uid_gid,
            "--entrypoint", "/opt/livingproof/bin/python",
            image, "-c", probe,
        ],
        check=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare")
    p_prep.add_argument("work_dir", type=Path)

    p_ver = sub.add_parser("verify")
    p_ver.add_argument("case", choices=sorted(CASE_PACKAGE))
    p_ver.add_argument("--image", required=True)
    p_ver.add_argument("--base-image", required=True)

    args = parser.parse_args(argv)
    if args.command == "prepare":
        prepare_cases(args.work_dir)
    elif args.command == "verify":
        verify_case(args.case, image=args.image, base_image=args.base_image)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
