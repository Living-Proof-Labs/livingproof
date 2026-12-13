#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Write $RUNNER_TEMP/image-bin/livingproof and append that directory to $GITHUB_PATH.
# The wrapper runs IMAGE with docker. Actions call livingproof from PATH and pass
# host paths, so the workspace and runner temp are mounted at those same paths.
# When IMAGE is a digest-pinned reference (name:tag@sha256:...) the wrapper passes it into the
# container as LIVINGPROOF_IMAGE_REF, so the verifier records which image it ran in. A local tag
# or an image built in this job has no digest to record, so nothing is passed.
# LIVINGPROOF_VERIFIER_COMMIT and LIVINGPROOF_VERIFIER_CI_RUN_URL, which verify-action sets from
# the workflow, are passed through like the other LIVINGPROOF_VERIFIER_* options, so the verifier
# records provenance.commit and provenance.ci_run_url. A verifier without those options ignores them.
# LIVINGPROOF_VERIFIER_MEDIA (verify-action's media input) and LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT are
# passed through like the other LIVINGPROOF_VERIFIER_* options, so the verifier in the image reads
# them as --media/--no-media and --robot-timeout.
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
ref=()
if [[ "${IMAGE:-}" =~ ^[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]]; then
  ref=(-e "LIVINGPROOF_IMAGE_REF=$IMAGE")
fi
exec docker run --rm -i \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e GH_TOKEN \
  -e LIVINGPROOF_VERIFIER_CONFIG \
  -e LIVINGPROOF_VERIFIER_OUTPUT \
  -e LIVINGPROOF_VERIFIER_EVALUATOR \
  -e LIVINGPROOF_VERIFIER_SCENARIO \
  -e LIVINGPROOF_VERIFIER_ROBOT \
  -e LIVINGPROOF_VERIFIER_ROBOT_TIMEOUT \
  -e LIVINGPROOF_VERIFIER_SIM \
  -e LIVINGPROOF_VERIFIER_MEDIA \
  -e LIVINGPROOF_VERIFIER_RESULT_FILE \
  -e LIVINGPROOF_VERIFIER_COMMIT \
  -e LIVINGPROOF_VERIFIER_CI_RUN_URL \
  ${ref[@]+"${ref[@]}"} \
  -v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE:ro" \
  -v "$RUNNER_TEMP:$RUNNER_TEMP" \
  -w "$PWD" \
  "$IMAGE" \
  "$@"
EOF
chmod 755 "$bindir/livingproof"
echo "$bindir" >> "$GITHUB_PATH"
