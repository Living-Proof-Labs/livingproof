# SPDX-License-Identifier: Apache-2.0
"""Check that a downloaded artifact holds every file its checksum list names, byte for byte.

`actions/download-artifact` can end without an error after extracting only part of an
artifact (actions/download-artifact#454). Release run 49141119053 (v14.1.2, job 151177261019)
left `development-image-amd64.tar` cut short and never extracted `image-amd64.tar` or the
wheels. `sha256sum --ignore-missing -c` skips files that are absent, so it reported one
unexplained checksum mismatch and the run stopped after the arm64 image was already pushed.

This check has no `--ignore-missing`: a listed file that is absent or differs is a failure,
and the failure names both kinds, so a caller can fetch the artifact again before it publishes.
"""

import argparse
import hashlib
from pathlib import Path
import sys

CHUNK = 1024 * 1024


class IncompleteArtifact(Exception):
    """Files named in the checksum list are absent (`missing`) or differ (`mismatched`)."""

    def __init__(self, missing, mismatched):
        super().__init__(f"{len(missing)} missing, {len(mismatched)} mismatched")
        self.missing = tuple(missing)
        self.mismatched = tuple(mismatched)


def parse_checksums(text):
    """Return `(name, digest)` pairs from `sha256sum` output, in order."""
    entries = []
    for line in text.splitlines():
        if not line.strip():
            continue
        digest, separator, name = line.partition(" ")
        name = name.removeprefix(" ").removeprefix("*")
        if not separator or len(digest) != 64 or not name:
            raise ValueError("Not a sha256sum line.")
        entries.append((name, digest.lower()))
    if not entries:
        raise ValueError("The checksum list names no files.")
    return entries


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact(directory, checksum_file):
    """Return the verified file names, or raise `IncompleteArtifact`."""
    directory = Path(directory)
    entries = parse_checksums((directory / checksum_file).read_text())
    missing, mismatched = [], []
    for name, expected in entries:
        path = directory / name
        if not path.is_file():
            missing.append(name)
        elif file_digest(path) != expected:
            mismatched.append(name)
    if missing or mismatched:
        raise IncompleteArtifact(missing, mismatched)
    return [name for name, _ in entries]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", help="Directory the artifact was downloaded into.")
    parser.add_argument("checksum_file", help="Checksum list inside it, e.g. SHA256SUMS-amd64.")
    args = parser.parse_args(argv)
    try:
        names = verify_artifact(args.directory, args.checksum_file)
    except IncompleteArtifact as error:
        for name in error.missing:
            print(f"::error::{name}: missing from the downloaded artifact", file=sys.stderr)
        for name in error.mismatched:
            print(f"::error::{name}: does not match its checksum", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"::error::Cannot read {args.checksum_file}: {type(error).__name__}", file=sys.stderr)
        return 1
    for name in names:
        print(f"{name}: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
