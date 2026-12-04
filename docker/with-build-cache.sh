#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Run a compose build with the last published development image as its cache source (#203).
# LIVINGPROOF_DEVELOPMENT_CACHE_FROM is set by tools/development_cache.py and stays unset when
# there is no earlier image with cache metadata, which builds without a cache source.
set -eu
if [ -z "${LIVINGPROOF_DEVELOPMENT_CACHE_FROM:-}" ]; then
    exec "$@"
fi
export COMPOSE_FILE="${COMPOSE_FILE:-compose.yml}:docker/compose.cache.yml"
exec "$@"
