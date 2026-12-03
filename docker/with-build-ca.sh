#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
if [ -z "${DEV_CA_BUNDLE:-}" ]; then
    exec "$@"
fi
# Bake reads only this project-local build secret. Exclude it from COPY and Git.
LIVINGPROOF_BUILD_CA_FILE=$(mktemp "$PWD/.build-ca.XXXXXXXX")
trap 'rm -f -- "$LIVINGPROOF_BUILD_CA_FILE"' EXIT
trap 'exit 1' HUP INT TERM
cat -- "$DEV_CA_BUNDLE" > "$LIVINGPROOF_BUILD_CA_FILE"
export LIVINGPROOF_BUILD_CA_FILE
export COMPOSE_FILE="${COMPOSE_FILE:-compose.yml}:docker/compose.build-ca.yml"
"$@"
