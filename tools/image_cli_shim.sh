#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Write $RUNNER_TEMP/image-bin/livingproof and append that directory to $GITHUB_PATH.
# The wrapper runs IMAGE with docker. Actions call livingproof from PATH and pass
# host paths, so the workspace and runner temp are mounted at those same paths.
set -euo pipefail

if [[ -z "${IMAGE:-}" ]]; then
  echo "IMAGE is required" >&2
  exit 1
fi
if [[ -z "${RUNNER_TEMP:-}" || -z "${GITHUB_PATH:-}" ]]; then
  echo "RUNNER_TEMP and GITHUB_PATH are required" >&2
  exit 1
fi

bindir="$RUNNER_TEMP/image-bin"
mkdir -p "$bindir"
cat > "$bindir/livingproof" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
exec docker run --rm -i \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e GH_TOKEN \
  -e LIVINGPROOF_VERIFIER_CONFIG \
  -e LIVINGPROOF_VERIFIER_OUTPUT \
  -e LIVINGPROOF_VERIFIER_EVALUATOR \
  -e LIVINGPROOF_VERIFIER_SCENARIO \
  -e LIVINGPROOF_VERIFIER_ROBOT \
  -e LIVINGPROOF_VERIFIER_SIM \
  -e LIVINGPROOF_VERIFIER_RESULT_FILE \
  -v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE:ro" \
  -v "$RUNNER_TEMP:$RUNNER_TEMP" \
  -w "$PWD" \
  "$IMAGE" \
  "$@"
EOF
chmod 755 "$bindir/livingproof"
echo "$bindir" >> "$GITHUB_PATH"
