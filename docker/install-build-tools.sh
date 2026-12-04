#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install packages for an image stage, on Debian (runtime, packaging) or Ubuntu
# (the ROS 2 Jazzy development image, #193). Every apt call is bounded by
# timeout and the whole update-and-install is retried; an index that fails to
# download stops the attempt (--error-on=any) instead of leaving apt with
# missing package lists. Downloaded packages stay in apt's cache between
# attempts, so a retry continues where the last one stopped. The image's own
# sources are never switched; APT_MIRROR is an explicit Debian-only override.
# LPL_APT_* settings exist for tests/unit/test_install_build_tools.py.
set -eu
apt_ca=
bundle=
if [ -s /run/secrets/ca ]; then
    bundle="$(mktemp)"
    cat /etc/ssl/certs/ca-certificates.crt /run/secrets/ca > "$bundle"
    chmod 644 "$bundle"
    apt_ca="-o Acquire::https::CAInfo=$bundle"
fi
mirror="${APT_MIRROR:-https://deb.debian.org}"
sources="${LPL_APT_SOURCES_DIR:-/etc/apt/sources.list.d}"
if [ -f "$sources/debian.sources" ]; then
    sed -i -E "s#^URIs: https?://deb\.debian\.org/#URIs: ${mirror%/}/#" "$sources/debian.sources"
elif [ -n "${APT_MIRROR:-}" ]; then
    echo "install-build-tools: APT_MIRROR only replaces Debian sources; these sources are unchanged" >&2
fi
# APT_ONLY_SOURCES names one .sources file to read instead of every source, for a
# stage that installs only from its distribution: the ROS 2 development stage reads
# ubuntu.sources and does not depend on packages.ros.org, which stays configured.
apt_sources=
if [ -n "${APT_ONLY_SOURCES:-}" ]; then
    parts="$(mktemp -d)"
    apt_sources="-o Dir::Etc::sourcelist=$sources/$APT_ONLY_SOURCES -o Dir::Etc::sourceparts=$parts"
    echo "install-build-tools: reading only $sources/$APT_ONLY_SOURCES" >&2
    grep -h '^URIs:' "$sources/$APT_ONLY_SOURCES"
else
    grep -h '^URIs:' "$sources"/*.sources || true
fi
attempts="${LPL_APT_ATTEMPTS:-3}"
apt_options="-o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"
attempt=1
# shellcheck disable=SC2086 # apt_ca, apt_options and apt_sources are deliberately split into words.
until timeout -k 10 "${LPL_APT_UPDATE_TIMEOUT:-180}" apt-get $apt_ca $apt_options $apt_sources update --error-on=any &&
    DEBIAN_FRONTEND=noninteractive timeout -k 10 "${LPL_APT_INSTALL_TIMEOUT:-600}" apt-get $apt_ca $apt_options $apt_sources install -y --no-install-recommends "$@"; do
    if [ "$attempt" -ge "$attempts" ]; then
        echo "install-build-tools: apt failed $attempts times against the sources above; not retrying" >&2
        rm -f "$bundle"
        exit 100
    fi
    echo "install-build-tools: apt attempt $attempt of $attempts failed; retrying the same sources" >&2
    attempt=$((attempt + 1))
    sleep "${LPL_APT_RETRY_DELAY:-15}"
done
rm -f "$bundle"
[ -z "${parts:-}" ] || rmdir "$parts"
rm -rf "${LPL_APT_LISTS_DIR:-/var/lib/apt/lists}"/*
