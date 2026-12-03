#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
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
sed -i -E "s#^URIs: https?://deb\.debian\.org/#URIs: ${mirror%/}/#" /etc/apt/sources.list.d/debian.sources
grep '^URIs:' /etc/apt/sources.list.d/debian.sources
apt-get $apt_ca -o APT::Update::Error-Mode=any update
apt-get $apt_ca install -y --no-install-recommends "$@"
rm -f "$bundle"
rm -rf /var/lib/apt/lists/*
