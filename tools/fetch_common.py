"""Fetch exact reviewed common-library release artifacts for packaging only."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

BASE = "https://github.com/Living-Proof-Labs/livingproof-common/releases/download/v1.0.51/"
FILES = {
    "livingproof_common-1.0.51-py3-none-any.whl":
        "7730a8993eaef465c3c301e2f32411e9ebadfc2c31d9f74cec03d9722b51aed1",
    "python3-livingproof-common_1.0.51_all.deb":
        "a7ca0210c4e209de4d93dcb2ed9448e6e0a289611e944a3bb13c7b97207f4ba8",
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
