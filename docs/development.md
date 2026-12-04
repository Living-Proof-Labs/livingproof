<!-- SPDX-License-Identifier: Apache-2.0 -->
# Development and installed-consumer verification

The Docker development target is one image for every repository: Ubuntu 24.04
with ROS 2 Jazzy and Python 3.12, then uv 0.12.23, Task 3.54.0, EGL, the mcap CLI,
Chromium runtime libraries, Node 24 with its npm, and jq. The Living Proof libraries
come last, in `/opt/livingproof`, so a library bump rebuilds only that layer
(`task test:development-image` checks this). Run `. /opt/ros/jazzy/setup.bash` to
use ROS. The devcontainer and CI reuse the image; project dependencies
come from committed `uv.lock`. No paid Codespace, nested Docker or mounted Docker
socket is needed to edit, test or run the CLI inside the development container.

## Start a development environment

Open the repository in its devcontainer. The default pulls the immutable released
development image pinned in `.devcontainer/devcontainer.json`; creation still
installs the editable checkout using its committed lock. CI replaces that image
selector with its verified candidate image before exercising the same lifecycle.
For an explicit source build, use `task dev:build` and `task dev:verify` through
Compose; that path continues to build the local Dockerfile development target.
The standard workspace mount is used,
matching Codespaces' `/workspaces` layout. `postCreateCommand` loads the optional
proxy certificate, then runs `task setup` and `livingproof --help`. The
development environment is on PATH, so the command works directly in an
interactive terminal. It is separate from system Python.

```sh
livingproof --help
task verify
livingproof capability report --help  # useful missing-plugin guidance
```

Reporter installation is an explicit opt-in:

```sh
task plugin:install
livingproof capability report --help
livingproof capability report validate artifacts/reporter/source/examples/bundle/manifest.json
```

This contributor task downloads and checksum-verifies the reporter release pinned
in `reporter-release.txt`, then installs its wheel into the same development
environment. It never runs implicitly when the CLI starts. `task setup` locks
root/tool dependencies while retaining
explicitly installed plugins (`uv sync --inexact`); rebuilding a fresh container
requires opting into the plugin again. These are development instructions;
Debian consumers install both `.deb` files with apt as described in the README.

Completion is optional. Generate and source the Bash script explicitly:

```sh
_LIVINGPROOF_COMPLETE=bash_source livingproof > /tmp/livingproof-completion.bash
. /tmp/livingproof-completion.bash
```

The previous v1.0.0 configuration installed into `/tmp/livingproof-venv` without
adding its bin directory to PATH. The current configuration uses a dedicated
`/opt/livingproof-dev/venv` on PATH and verifies direct command access in the
lifecycle. No browser screenshot by itself establishes a container build failure;
inspect the actual creation log and `command -v livingproof` when diagnosing startup.

## Common commands

On a Linux Docker/Compose host, `task dev:build` and `task dev:verify` use the same
Docker target. Inside a prepared environment use `task setup` and `task verify`
directly. Unit tests collect only `tests/unit`, never tests in downloaded plugin sources.

`task package` builds the required wheel and source archive. After that,
`task package:debian` can build the optional `Architecture: all` Debian package
using PyPA installer and native `dpkg-deb`. No custom wheel installer or vendored
virtual environment is shipped. `task images` is a host/CI command requiring Docker: it
stages native wheels from the lock, including the image-only Reporter PyPI wheel,
checks their hashes and installs them offline into the single runtime image.
This does not select a Reporter Debian package or change standalone dependencies.
Version selection comes from Git tags or `SETUPTOOLS_SCM_PRETEND_VERSION` in release CI.

```sh
task setup
task verify
task package
task images
task test:installed
```

The installed suite exercises native distribution containers with only package
assets, fixture data and a test harness mounted. Application checkouts are absent.
It tests root-alone guidance, explicit reporter installation, stored decision rendering,
terminal/JSON/HTML/CSV parity, errors, completion, uninstall independence and
package metadata. `task test:installed` gates Python distributions and the native
runtime image. `task test:debian` exercises the optional Debian asset and distro
compatibility, including completion installation and removal. Both native CI
architectures must verify the **same amd64-built all.deb** before it is included
in a release. Missing or failed Debian checks warn without blocking Python or
image delivery. Public consumption checks Debian only when it was published.

## Actual devcontainer lifecycle

Install the reference `@devcontainers/cli@0.89.0` in the host tool environment, then:

```sh
task test:devcontainer
```

The test calls `devcontainer up`, runs the configured creation hook, executes
interactive commands, opts into the reporter, produces a report, restarts the
container and checks commands/completion again. It removes its own test container.
This verifies the actual configuration lifecycle, not a live browser editor session.
For a Debian mirror override of the packaging and runtime stages, export
`APT_MIRROR` (an origin such as `https://cloudfront.debian.net`) before the explicit
source build, `task dev:build`. The Ubuntu development stage keeps its Ubuntu sources;
every apt step is bounded, retried and stops on a failed index download.
The image disables the base image's packages.ros.org source (`Enabled: no` in
`/etc/apt/sources.list.d/ros2.sources`), so neither its build nor a repository's own
`apt-get update` (even with `--error-on=any`) depends on that server. ROS 2 Jazzy itself
is already installed. To install more `ros-jazzy-*` packages with apt, delete that
`Enabled: no` line as root before `apt-get update`.
`task dev:*` and the devcontainer pass `HTTP_PROXY`, `HTTPS_PROXY`,
`NO_PROXY` and their lowercase forms into the development container when the
host has set them. To trust a TLS-intercepting proxy, set `DEV_CA_BUNDLE` to a
PEM certificate file on the host before `task dev:verify` or `devcontainer up`.
The file is mounted at `/run/livingproof/extra-ca.crt`, outside the system
certificate directory. When that file contains a certificate, the container
appends it to the system bundle, stores the result in a new private file, and
exports `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `PIP_CERT`,
`GIT_SSL_CAINFO`, `UV_NATIVE_TLS` and `UV_SYSTEM_CERTS` for uv, git and Python
builds. When a proxy is set, `localhost`, `127.0.0.1` and `::1` are added to
`NO_PROXY`. With `DEV_CA_BUNDLE` unset, the mount is `/dev/null` and those
certificate variables stay unset.
When `DEV_CA_BUNDLE` is set, the packaging and development build tasks pass
the certificate contents as the optional BuildKit secret `ca`. apt uses the extra certificate for that step. The
pinned tooling image supplies Task.
`DEVCONTAINER_CONFIG` selects a local devcontainer override; it must not change
project commands or silently skip lifecycle hooks. No paid Codespaces are started
by CI.

## Visible CI results and release evidence

`pytest` emits individual JUnit cases for unit, installed-package, devcontainer
and registry suites. The job summary lists the cases. The reporting check run is
created already completed, so a failed follow-up update cannot leave it in
progress. Summaries link to check views and raw reports, retained for 14 days.
Report publication and upload are attempted after failure; required failing tests retain
their nonzero exit status and block release. Debian test logs are separate
warning-only evidence, not part of the required test report. A missing or unreadable report fails
the job. A failure to create or update the reporting check run is a warning and
does not by itself fail the job.
Forks retain summaries/artifacts; a read-only fork token cannot publish Checks.

A deliberate test-only failure is used during adoption to verify that a failed
case and the failing workflow remain visible; its historical run is linked in
the PR. It is removed before the green merge. Historical trend dashboards are not
claimed. Compatibility JSON/Markdown is generated from actual runtime probes;
missing probes are NOT_COMPLETED and failed cases remain FAIL.

The adopted shared baseline is
[collaboration-guidelines v6.0.0](https://github.com/Living-Proof-Labs/collaboration-guidelines/tree/v6.0.0).
The release engine remains pinned independently to v4.0.0; documentation adoption
does not upgrade executable release workflows.
The host orchestration suite uses the same locked Python tools because it must
control native Docker; app setup/tests/builds also run in the shared development
image. Release details are in [release operation](../.github/RELEASE.md).

The [installed-user pilot and generated documentation](verification.md) adds
executable feature scenarios and a browsable command/scenario reference alongside
these existing regression suites. Its scope and untested areas are explicit.

## Reproduce a release's packaging environment

The private packaging target builds the checkout wheel and source archive before
the runtime exists. On each native architecture, the runtime installs the staged
wheels offline. Development inherits that runtime and its installed packages
in `/opt/livingproof`. It adds development tools and retains the separate writable
checkout environment for editable work. The release publishes the tested image as
`ghcr.io/living-proof-labs/livingproof:VERSION-development`. The release's checksum-verified `registry-amd64.json` or
`registry-arm64.json` contains its anonymously verified `development.image` manifest
digest and matching CI image ID. Use that immutable reference, not a moving tag:

```sh
export LIVINGPROOF_DEVELOPMENT_IMAGE=ghcr.io/living-proof-labs/livingproof@sha256:RELEASE_MANIFEST_DIGEST
docker pull "$LIVINGPROOF_DEVELOPMENT_IMAGE"
python tools/development_image.py config "$LIVINGPROOF_DEVELOPMENT_IMAGE" .devcontainer/released.json
devcontainer up --workspace-folder . --override-config .devcontainer/released.json
docker compose run --pull never --rm --user "$(id -u):$(id -g)" development bash -c 'task setup && task package'
```

Use the corresponding source release checkout to reproduce its package provenance.
The generated devcontainer configuration retains the normal non-root user, CA mount
and post-create setup; it replaces only the build with the digest-pinned image.
The workspace is writable for generated packages; no host Docker socket or registry
credentials are mounted. PR and merge-group jobs use checksummed image archives and
never publish to GHCR. Developers changing the Dockerfile can still use `task dev:build`.

Release builds reuse the last published development image as a layer cache (#203). Every
build keeps inline cache metadata in the image (`BUILDKIT_INLINE_CACHE`). The build job
runs `tools/development_cache.py`, which finds the newest earlier
`<version>-development-<arch>` image that carries that metadata and exports it as
`LIVINGPROOF_DEVELOPMENT_CACHE_FROM`; `task dev:layer` then builds with it as `cache_from`
(`docker/with-build-cache.sh`). Unchanged tool layers come out byte for byte the same, so a
consumer updating the image pulls only the changed library layer. When no earlier image has
the metadata, or the registry cannot be read or sends a malformed or endless reply, the build
runs without a cache source and never fails for it. So that reused tool layers still pick up
Ubuntu security updates, the workflow passes the UTC year-month as `TOOLS_EPOCH` ahead of the
apt steps: releases in the same month share their tool layers, and the first release of a new
month rebuilds them from the current archive. Images published before this change carry no
cache metadata, so the first release built this way gets no reuse and the saving starts with
the one after it.
`task test:development-image` checks the reuse: it pushes the built image to a throwaway
registry, clears the builder cache, rebuilds with that image as `cache_from`, and requires
the same tool-layer digests; it also requires that a new `TOOLS_EPOCH` rebuilds every apt
step.
