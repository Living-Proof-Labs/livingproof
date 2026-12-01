"""Fetch exact reviewed common-library release artifacts for packaging only."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

BASE = "https://github.com/Living-Proof-Labs/livingproof-common/releases/download/v1.0.1/"
FILES = {
    "livingproof_common-1.0.1-py3-none-any.whl":
        "949271786ddfd7d71682855cb6c236c441e2795aece080db80148d357e42c2df",
    "python3-livingproof-common_1.0.1_all.deb":
        "69d9c1e4900d565744e093e301a40b34386754390d05e7e79a0f78121d1800cd",
}


def fetch(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for filename, expected in FILES.items():
        target = destination / filename
        content = target.read_bytes() if target.exists() else urlopen(
            BASE + filename, timeout=60).read()
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError("Common library release checksum mismatch: " + filename)
        target.write_bytes(content)


if __name__ == "__main__":
    fetch(Path(__file__).resolve().parents[1] / "dist")
