#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Usage: tools/run_archive_check.sh DISTRIBUTION_DIR VERSION
# Run the archive checks in the released development image that .devcontainer pins, as the
# caller, with the checkout and the archives mounted read-only.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
dist=$(realpath "$1")
version=$2
image=$(python3 "$root/tools/installed_archive.py" image)
docker run --rm --user "$(id -u):$(id -g)" \
  -e HOME=/tmp/home -e UV_CACHE_DIR=/tmp/archive-uv-cache \
  -e UV_PYTHON_DOWNLOADS=never -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$root:/workspace/livingproof:ro" -v "$dist:/archives:ro" \
  "$image" bash tools/check_pypi_archives.sh /archives "$version"
