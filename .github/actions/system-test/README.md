<!-- SPDX-License-Identifier: Apache-2.0 -->
# System test helpers action

This composite action forwards inputs to the `livingproof` package's system-test
and image-overlay helpers so callers can prepare a tested runtime image and
expose its `livingproof` CLI shim without writing a per-repository `Dockerfile`.

## Overlay a wheel directory onto a released runtime image

Use `step: prepare-image` with `wheel-dir` to install one or more
checksum-verified wheels onto a digest-pinned `livingproof` runtime image via
`docker commit` (no `Dockerfile`), run an optional post-install command, set
persistent environment variables, and create writable cache directories for
unprivileged `setup-shim` runs.

### Inputs for `step: prepare-image` (overlay mode)

| Input | Required | Description |
| --- | --- | --- |
| `base-image` | Yes | Released runtime image (`ghcr.io/living-proof-labs/livingproof:<version>@sha256:...`). Pulled automatically if absent locally. |
| `wheel-dir` | Yes | Directory containing one or more `*.whl` files and `SHA256SUMS`. Cannot be combined with `candidate-artifact`. |
| `env` | No | Newline-separated `KEY=VALUE` pairs set in the container during `post-install` and persisted on the committed image. |
| `post-install` | No | Shell command run inside the container as root after `pip install --no-deps --no-index --force-reinstall /mnt/wheels/*.whl` and `pip check`. Unset any `env` variable whose package import checks the target directory before creation (such as `env -u LIVINGPROOF_BOOSTER_T1_ROOT`). |
| `writable-dirs` | No | Whitespace-separated literal absolute paths created with `mkdir -p` and `chmod 1777` after `post-install`. |
| `target-image` | No | Optional Docker image tag for the committed image (defaults to a unique `livingproof-system-test:overlay-...` tag). |
| `expected-verifier` | No | Optional exact `livingproof-verifier` version required in the committed image. |

### Outputs

- `image`: Committed Docker image tag to pass to `step: setup-shim`.
- `verifier-version`: Installed `livingproof-verifier` version in the committed image, if present.
- `wheel-name`: Installed wheel filename (comma-separated when multiple wheels are staged).
- `wheel-sha256`: SHA-256 digest of the installed wheel (or manifest digest for multiple wheels).

### Example: robot wheel with asset fetch and cache directory

```yaml
- name: Overlay candidate robot wheel onto the runtime image
  id: image
  uses: Living-Proof-Labs/livingproof/.github/actions/system-test@<commit> # <tag>
  with:
    step: prepare-image
    base-image: ghcr.io/living-proof-labs/livingproof:17.0.20@sha256:57776df63d5dcadf39345d3fe7e6f6cb55b52fb5f2fd8761f7c24daeb90ff6b5
    wheel-dir: ${{ runner.temp }}/t1-wheel
    env: |
      LIVINGPROOF_BOOSTER_T1_ROOT=/opt/livingproof-booster-t1
    post-install: env -u LIVINGPROOF_BOOSTER_T1_ROOT python -m lpl_t1.runtime /opt/livingproof-booster-t1 --fetch --group playground --group menagerie
    writable-dirs: /opt/livingproof-booster-t1/.cache/t1-model

- name: Put the overlaid image command first on PATH
  uses: Living-Proof-Labs/livingproof/.github/actions/system-test@<commit> # <tag>
  with:
    step: setup-shim
    image: ${{ steps.image.outputs.image }}
```

### Example: evaluator wheel overlay with `pip check`

```yaml
- name: Overlay candidate evaluator wheel onto the runtime image
  id: image
  uses: Living-Proof-Labs/livingproof/.github/actions/system-test@<commit> # <tag>
  with:
    step: prepare-image
    base-image: ghcr.io/living-proof-labs/livingproof:17.0.20@sha256:57776df63d5dcadf39345d3fe7e6f6cb55b52fb5f2fd8761f7c24daeb90ff6b5
    wheel-dir: smoke-image/candidate
```

`prepare-image` verifies `SHA256SUMS` on the host before creating the
container, installs the wheels offline with
`pip install --no-deps --no-index --force-reinstall`, runs `pip check`,
executes `post-install`, prepares `writable-dirs`, ensures `/opt/livingproof`
remains readable by unprivileged users, and restores the base image's
`ENTRYPOINT` and `CMD` via `docker commit`.

The same operation is exposed on the CLI as
`livingproof system-test overlay-image`.

## Using development-based images (for example, `livingproof-gazebo`)

Images built from `livingproof:<version>-development` keep
`ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]`, which executes its
arguments directly. Pull the image first (via `step: load-image` or
`step: prepare-image`) before running `step: setup-shim` so the generated
`livingproof` wrapper detects that entrypoint and runs
`/opt/livingproof/bin/livingproof` through it while keeping optional
certificate setup intact.
