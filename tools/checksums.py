# SPDX-License-Identifier: Apache-2.0
"""Write checksums for the exact wheel and source release assets."""
import hashlib
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "dist"
wheel, = root.glob("livingproof-*-py3-none-any.whl")
source, = root.glob("livingproof-*.tar.gz")
assets = sorted([wheel, source])
(root / "SHA256SUMS").write_text("".join(
    f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in assets))
