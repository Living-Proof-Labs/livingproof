#!/usr/bin/env python3
"""Install the pinned public Cloudsmith ROS 2 Jazzy apt source.

The repository key is fetched over HTTPS at image build time and installed in a
dedicated keyring. It is never placed in apt's global trusted keyring. The
fingerprint was independently checked when this source was introduced:
32B4068A26E6D30FB359D9A9217CDA1BD5802119.
"""
from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

KEY_URL = "https://dl.cloudsmith.io/public/living-proof-labs/ros-jazzy/gpg.217CDA1BD5802119.key"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("keyring")
    parser.add_argument("--enable", action="store_true")
    args = parser.parse_args()

    source = Path(args.source)
    destination = Path(args.destination)
    keyring = Path(args.keyring)
    if not source.is_file():
        raise SystemExit(f"missing source declaration: {source}")

    for path in (destination, keyring):
        path.parent.mkdir(parents=True, exist_ok=True)

    # Cloudsmith publishes an ASCII-armored public key, which apt accepts directly
    # when the keyring uses the .asc extension. Download atomically so a failed
    # connection cannot leave a partial trusted key in the image.
    with tempfile.NamedTemporaryFile(dir=keyring.parent, delete=False) as tmp:
        temporary_key = Path(tmp.name)
        try:
            request = Request(KEY_URL, headers={"User-Agent": "livingproof-image"})
            with urlopen(request, timeout=30) as response:
                shutil.copyfileobj(response, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        except Exception:
            temporary_key.unlink(missing_ok=True)
            raise
    temporary_key.replace(keyring)

    content = source.read_text(encoding="utf-8")
    if args.enable:
        content = content.replace("Enabled: no", "Enabled: yes", 1)
    destination.write_text(content, encoding="utf-8")
    os.chmod(destination, 0o644)
    os.chmod(keyring, 0o644)


if __name__ == "__main__":
    main()
