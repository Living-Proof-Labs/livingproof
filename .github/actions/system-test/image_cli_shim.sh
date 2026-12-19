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
# GITHUB_OUTPUT is passed through so verify-action v2.0.0+ (which no longer uses
# LIVINGPROOF_VERIFIER_RESULT_FILE) receives verifier step outputs; LIVINGPROOF_VERIFIER_RESULT_FILE
# remains passed through for verify-action v1.x callers.
# Images layered on the development image (such as livingproof-gazebo) keep
# ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"], which execs its arguments directly.
# Pull such images before setup-shim (as load-image and prepare-image do) so this script
# can detect that entrypoint and invoke /opt/livingproof/bin/livingproof through it.
set -euo pipefail

if [[ -z "${IMAGE:-}" ]]; then
  echo "IMAGE is required" >&2
  exit 1
fi
if [[ -z "${RUNNER_TEMP:-}" || -z "${GITHUB_PATH:-}" ]]; then
  echo "RUNNER_TEMP and GITHUB_PATH are required" >&2
  exit 1
fi

entrypoint_json="$(docker image inspect --format '{{json .Config.Entrypoint}}' "$IMAGE" 2>/dev/null || true)"
entrypoint_json="${entrypoint_json//[[:space:]]/}"
cli_prefix_line='cli_prefix=()'
if [[ "$entrypoint_json" == '["/usr/local/bin/dev-entrypoint.sh"]' ]]; then
  cli_prefix_line='cli_prefix=(/opt/livingproof/bin/livingproof)'
fi

bindir="$RUNNER_TEMP/image-bin"
mkdir -p "$bindir"
{
  echo '#!/usr/bin/env bash'
  echo 'set -euo pipefail'
  echo "$cli_prefix_line"
  cat <<'EOF'
ref=()
if [[ "${IMAGE:-}" =~ ^[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]]; then
  ref=(-e "LIVINGPROOF_IMAGE_REF=$IMAGE")
fi
output_mounts=()
github_output_arg="${GITHUB_OUTPUT:-}"
github_output_arg="${github_output_arg#"${github_output_arg%%[![:space:]]*}"}"
github_output_arg="${github_output_arg%"${github_output_arg##*[![:space:]]}"}"
if [[ -n "$github_output_arg" && ! -d "$github_output_arg" ]]; then
  runner_temp_abs="$({ cd -- "$RUNNER_TEMP" && pwd -P; } 2>/dev/null || printf '%s' "${RUNNER_TEMP%/}")"
  workspace_abs=""
  if [[ -n "${GITHUB_WORKSPACE:-}" && -d "$GITHUB_WORKSPACE" ]]; then
    workspace_abs="$({ cd -- "$GITHUB_WORKSPACE" && pwd -P; } 2>/dev/null || printf '%s' "${GITHUB_WORKSPACE%/}")"
  fi
  output_dir="$(dirname -- "$github_output_arg")"
  if [[ -e "$github_output_arg" ]]; then
    github_output_abs="$(readlink -f -- "$github_output_arg")"
  elif [[ -d "$output_dir" ]]; then
    github_output_abs="$(cd -- "$output_dir" && pwd -P)/$(basename -- "$github_output_arg")"
  else
    github_output_abs="$github_output_arg"
  fi
  if [[ "$github_output_arg" != "${RUNNER_TEMP%/}"/* || "$github_output_abs" != "$runner_temp_abs"/* ]] || [[ -n "$workspace_abs" && ( "$github_output_abs" == "$workspace_abs" || "$github_output_abs" == "$workspace_abs"/* ) ]]; then
    mkdir -p -- "$output_dir"
    if [[ ! -e "$github_output_arg" ]]; then
      : > "$github_output_arg"
      github_output_abs="$(readlink -f -- "$github_output_arg")"
    fi
    if [[ "$github_output_abs" == "$github_output_arg" ]]; then
      output_mounts=(-v "$github_output_arg:$github_output_arg")
    else
      output_mounts=(-e "GITHUB_OUTPUT=$github_output_abs" -v "$github_output_abs:$github_output_abs")
    fi
  fi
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
  -e GITHUB_OUTPUT \
  ${ref[@]+"${ref[@]}"} \
  -v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE:ro" \
  -v "$RUNNER_TEMP:$RUNNER_TEMP" \
  ${output_mounts[@]+"${output_mounts[@]}"} \
  -w "$PWD" \
  "$IMAGE" \
  ${cli_prefix[@]+"${cli_prefix[@]}"} \
  "$@"
EOF
} > "$bindir/livingproof"
chmod 755 "$bindir/livingproof"
echo "$bindir" >> "$GITHUB_PATH"
