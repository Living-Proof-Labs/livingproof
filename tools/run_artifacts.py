# SPDX-License-Identifier: Apache-2.0
"""Name an artifact that a later job in the same workflow run downloads.

A failed-jobs rerun runs only the failed jobs and their dependents under a new
`github.run_attempt`. Jobs that passed are not rerun, so their artifacts keep the
attempt that uploaded them. Release run 49086994245 attempt 2 asked for
`verifier-candidate-dist-49086994245-2`, but only attempt 1 had uploaded the candidate,
so all three candidate system-test jobs failed and v12.3.4 skipped PyPI.

The name is keyed on the run alone. Any attempt finds the artifact the producing attempt
uploaded, and the producer uploads with overwrite, so a full rerun replaces the earlier
attempt's artifact instead of leaving two with one name.
"""

import argparse
import os
from pathlib import Path


def run_artifact(prefix, run_id):
    """Return the artifact name for this run; the same for every attempt of the run."""
    if not prefix or not str(run_id).strip():
        raise ValueError("An artifact prefix and a GitHub run id are required.")
    return f"{prefix}-{run_id}"


def main(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("prefix", help="Artifact name prefix, e.g. verifier-candidate-dist.")
    parser.add_argument("--key", default="name", help="GITHUB_OUTPUT key to write (default: name).")
    args = parser.parse_args(argv)
    name = run_artifact(args.prefix, environ.get("GITHUB_RUN_ID", ""))
    print(name)
    if output := environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a") as stream:
            stream.write(f"{args.key}={name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
