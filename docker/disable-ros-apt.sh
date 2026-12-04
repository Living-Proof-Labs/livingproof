#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Switch off the apt source for packages.ros.org in the ROS 2 development image (#199).
# The base image ships it, so a plain `apt-get update` (also in a repository's own
# Dockerfile, with errors on) would fail whenever packages.ros.org is erroring, while
# the image and its consumers install only Ubuntu packages. The file stays in place with
# `Enabled: no`; delete that line (as root) to install ros-jazzy-* packages with apt.
# LPL_APT_SOURCES_DIR exists for tests/unit/test_disable_ros_apt.py.
set -eu
sources="${LPL_APT_SOURCES_DIR:-/etc/apt/sources.list.d}"
for file in "$sources"/*.sources; do
    [ -e "$file" ] || continue
    grep -q '^URIs:.*packages\.ros\.org' "$file" || continue
    grep -q '^Enabled:' "$file" && continue
    # --follow-symlinks: the base image links this file to the ros2-apt-source package's copy.
    sed -i --follow-symlinks '1i Enabled: no' "$file"
    echo "disable-ros-apt: disabled $file"
done
