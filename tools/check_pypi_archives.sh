#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Install the wheel and the source archive separately, each in a fresh environment, and exercise
# them. Runs inside the released development image through tools/run_archive_check.sh.
set -euo pipefail
dist=$(realpath "$1")
export RELEASE_VERSION=$2
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"
for archive in "livingproof-$RELEASE_VERSION-py3-none-any.whl" \
    "livingproof-$RELEASE_VERSION.tar.gz"; do
  env_dir="$(mktemp -d -p "$scratch")"
  uv --no-config venv --python 3.12 --no-python-downloads "$env_dir"
  uv --no-config --no-cache pip install --python "$env_dir/bin/python" \
    --index-url https://pypi.org/simple/ "$dist/$archive"
  uv --no-config pip check --python "$env_dir/bin/python"
  "$env_dir/bin/python" -I "$root/tools/installed_archive.py" check "$RELEASE_VERSION"
  "$env_dir/bin/livingproof" --help
  "$env_dir/bin/livingproof" plugins status |
    grep -F 'livingproof-capability-report: not installed'
  if "$env_dir/bin/livingproof" capability report --help > "$env_dir/missing-report" 2>&1; then
    echo 'Capability Report was unexpectedly available in a standalone install'
    exit 1
  fi
  grep -F 'No packages are installed automatically' "$env_dir/missing-report"
done
