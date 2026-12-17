#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install the GitHub CLI from its checksummed GitHub release for the target architecture.
# release-action's recovery and draft-release steps run gh inside the development image.
set -eu

: "${GH_VERSION:?set GH_VERSION to the GitHub CLI release version}"

arch="$(dpkg --print-architecture)"
case "$arch" in
    amd64|arm64) ;;
    *) echo "Unsupported architecture: $arch" >&2; exit 1 ;;
esac

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT

if [ -s /run/secrets/ca ]; then
    if [ -s /etc/ssl/certs/ca-certificates.crt ]; then
        cat /etc/ssl/certs/ca-certificates.crt /run/secrets/ca > "$tmp_dir/ca-bundle.crt"
        export CURL_CA_BUNDLE="$tmp_dir/ca-bundle.crt"
    else
        export CURL_CA_BUNDLE=/run/secrets/ca
    fi
fi

archive="gh_${GH_VERSION}_linux_${arch}.tar.gz"
cd "$tmp_dir"
curl --connect-timeout 15 --max-time 120 --retry 4 --retry-all-errors --retry-delay 5 \
    --proto '=https' --tlsv1.2 -fsSLO \
    "https://github.com/cli/cli/releases/download/v${GH_VERSION}/${archive}"
curl --connect-timeout 15 --max-time 120 --retry 4 --retry-all-errors --retry-delay 5 \
    --proto '=https' --tlsv1.2 -fsSLO \
    "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_checksums.txt"
grep -Eq "^[0-9a-f]{64}  ${archive}$" "gh_${GH_VERSION}_checksums.txt"
grep -E "^[0-9a-f]{64}  ${archive}$" "gh_${GH_VERSION}_checksums.txt" | sha256sum -c -
tar -xzf "$archive" "gh_${GH_VERSION}_linux_${arch}/bin/gh"
install -m 0755 "gh_${GH_VERSION}_linux_${arch}/bin/gh" /usr/local/bin/gh
/usr/local/bin/gh --version
