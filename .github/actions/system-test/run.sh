#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

action_dir="${ACTION_PATH:?ACTION_PATH is required}"

case "${INPUT_STEP:?INPUT_STEP is required}" in
  plan)
    matrix="$(livingproof system-test plan --sim "${SIM:-mock}" --expected "${EXPECTED:-}")"
    echo "matrix=${matrix}" >> "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
    ;;
  stage-inputs)
    livingproof system-test stage-inputs --root "${INPUTS_DIR:?INPUTS_DIR is required}" \
      --config "${CONFIG:-}" --evaluators "${EVALUATORS:-}" >> "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
    ;;
  load-image)
    python3 "$action_dir/system_test.py" load-image
    ;;
  prepare-image)
    python3 "$action_dir/system_test.py" prepare-image
    ;;
  setup-shim)
    echo "IMAGE=${IMAGE:?IMAGE is required}" >> "$GITHUB_ENV"
    bash "$action_dir/image_cli_shim.sh"
    ;;
  check-image)
    python3 "$action_dir/system_test.py" check-image
    ;;
  stage-config)
    fixture_dir="${RUNNER_TEMP:?RUNNER_TEMP is required}/system-test-fixture-${MOCK:-pass}"
    mkdir -p "$fixture_dir"
    cp "$action_dir/config.json" "$fixture_dir/"
    echo "config-path=$fixture_dir/config.json" >> "$GITHUB_OUTPUT"
    ;;
  verify-verdict)
    python3 "$action_dir/system_test.py" verify-verdict
    ;;
  verify-run)
    results_dir="${RUNNER_TEMP}/integration-results-${MOCK}"
    rel_run="${RUN_JSON#${results_dir}/}"
    if [ -n "${SYNC_PROVENANCE:-}" ]; then
      python3 -c '
import json, os
from pathlib import Path
p = Path(os.environ["RUN_JSON"])
doc = json.loads(p.read_text(encoding="utf-8"))
doc.setdefault("provenance", {})["sync"] = json.loads(os.environ["SYNC_PROVENANCE"])
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
'
    fi
    docker run --rm --network none \
      -v "${results_dir}:/mnt/results:ro" \
      -v "${action_dir}:/mnt/tools:ro" \
      --entrypoint /opt/livingproof/bin/python \
      "$IMAGE" \
      /mnt/tools/check_system_run.py verify-run "/mnt/results/${rel_run}" \
        --expected-verdict "$EXPECTED" \
        --expected-verifier-version "$EXPECTED_VERIFIER" \
        --expected-simulator "${SIM:-mock}"
    ;;
  verify-report)
    publish="${RUNNER_TEMP}/integration-report-${MOCK}"
    docker run --rm --network none \
      -v "${publish}:/mnt/publish:ro" \
      -v "${action_dir}:/mnt/tools:ro" \
      --entrypoint /opt/livingproof/bin/python \
      "$IMAGE" \
      /mnt/tools/check_system_run.py verify-report /mnt/publish \
        --run-id "$RUN_ID" \
        --expected-verdict "$EXPECTED" \
        --expected-verifier-version "$EXPECTED_VERIFIER" \
        --expected-simulator "${SIM:-mock}"
    ;;
  record)
    python3 "$action_dir/system_test.py" record
    ;;
  *)
    echo "Unknown system-test step: $INPUT_STEP" >&2
    exit 2
    ;;
esac
