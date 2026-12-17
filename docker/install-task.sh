#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install Task from its checksummed GitHub release for the target architecture.
set -eu

: "${TASK_VERSION:?set TASK_VERSION to the Task release version}"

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

cd "$tmp_dir"
curl --connect-timeout 15 --max-time 120 --retry 4 --retry-all-errors --retry-delay 5 \
    --proto '=https' --tlsv1.2 -fsSLO \
    "https://github.com/go-task/task/releases/download/v${TASK_VERSION}/task_linux_${arch}.tar.gz"
curl --connect-timeout 15 --max-time 120 --retry 4 --retry-all-errors --retry-delay 5 \
    --proto '=https' --tlsv1.2 -fsSLO \
    "https://github.com/go-task/task/releases/download/v${TASK_VERSION}/task_checksums.txt"
grep -Eq "^[0-9a-f]{64}  task_linux_${arch}\\.tar\\.gz$" task_checksums.txt
grep -E "^[0-9a-f]{64}  task_linux_${arch}\\.tar\\.gz$" task_checksums.txt | sha256sum -c -
tar -xzf "task_linux_${arch}.tar.gz" task
install -m 0755 task /usr/local/bin/task
/usr/local/bin/task --version
