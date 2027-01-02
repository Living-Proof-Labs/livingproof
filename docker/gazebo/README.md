<!-- SPDX-License-Identifier: Apache-2.0 -->
# Optional Gazebo Harmonic image (`livingproof-gazebo`)

This directory builds `ghcr.io/living-proof-labs/livingproof-gazebo:<version>`,
an optional container image derived from the released
`ghcr.io/living-proof-labs/livingproof:<version>-development` image with the
locked Gazebo Harmonic packages installed once at image build time
([#440](https://github.com/Living-Proof-Labs/livingproof/issues/440)).

- **Runtime and shared development images are unchanged.** The root
  `Dockerfile` and every other repository keep using `livingproof:<version>`
  and `livingproof:<version>-development`.
- **MuJoCo remains the suggested runtime.** This image is the optional Gazebo
  choice. Gazebo robot spawning and robot model contract changes remain paused.
- **Platform support:** `linux/amd64` and `linux/arm64`, built and verified
  natively on `ubuntu-24.04` and `ubuntu-24.04-arm`
  ([#441](https://github.com/Living-Proof-Labs/livingproof/issues/441)).
- **Immutable tags:** Published versions use `<version>-amd64`,
  `<version>-arm64`, and the multi-arch manifest index `<version>`, and are
  never overwritten. No `latest` or moving tag is pushed. If pushing an
  architecture tag succeeds and creating `<version>` fails transiently, a retry
  refuses to overwrite existing immutable tags and needs a new version tag.

## Provenance of pinned apt inputs

Copied verbatim from
`Living-Proof-Labs/livingproof-sim-gazebo` at commit
`641229bd44805d3c161950eb80d2af79ef37c467`
([#189](https://github.com/Living-Proof-Labs/livingproof-sim-gazebo/pull/189)):

Since then the snapshot and both locks were refreshed here to
`20261221T000000Z`. The `ros:jazzy-ros-base-noble` digest update in the
development image (livingproof 17.8.9 onward) brought
`libcurl4t64` 8.5.0-2ubuntu10.17, while the 20261216 snapshot only offered
`libcurl4-openssl-dev` 8.5.0-2ubuntu10.16, which depends on exactly
`libcurl4t64` (= 8.5.0-2ubuntu10.16). The locked install therefore failed on
both architectures. The refreshed locks pin `libcurl4-openssl-dev`
8.5.0-2ubuntu10.17 and the matching `libgdk-pixbuf` 2.42.10+dfsg-3ubuntu3.4
packages; the other pins and `apt-install.sh` remain unchanged from the copy,
while `install-gazebo-apt.sh` later raised the default `LPL_APT_DEADLINE` and
`LPL_APT_INSTALL_TIMEOUT` to `2400` seconds for slow `arm64` snapshot downloads
([#502](https://github.com/Living-Proof-Labs/livingproof/issues/502)).

The snapshot and both locks were refreshed again to
`20261229T000000Z` after the `ros:jazzy-ros-base-noble` digest update in
[livingproof#538](https://github.com/Living-Proof-Labs/livingproof/pull/538)
brought `libkrb5*` 1.20.1-6ubuntu2.13 to the development image. The
`20261221T000000Z` snapshot and its locked Kerberos packages required
1.20.1-6ubuntu2.12, so the Gazebo install failed on both architectures
([#545](https://github.com/Living-Proof-Labs/livingproof/issues/545)).
The `amd64` and `arm64` locks now use the Kerberos, `libheif`, `libcaca0`,
and `libcurl4-openssl-dev` versions available in the refreshed snapshot.

The SHA-256 values below record the original copied files.

| File | SHA-256 |
| --- | --- |
| `ubuntu-snapshot.pin` | `47804b2f0ced3b43cb5c688f88088e12b89966afbf17b9bfdb7edc94efef9190` |
| `ubuntu-packages.lock` | `8e0fe9b68ed4207f038e3fa7c8d8d2b1f982ac732872ffd7e9f0a39c9228ff56` |
| `ubuntu-packages-arm64.lock` | `5d7973c7bb23bbd72b795ed024c0f16c259c521fe82deee359cfca8d79ff19e0` |
| `gazebo.gpg` | `15d0300460e0c9c0efb21fa9770c0bf228988a07d71c4fac985c2161954a25a4` |
| `apt-install.sh` | `ab6ba3298c761be6e7ad1b5619f7c7fe74eea7390833100c2f786acee016f65a` |
| `install-gazebo-apt.sh` | `5b8458447cdb442d23fc47c3e924b79c60696a0e899c8e6cc650839770c43877` |

## Python environments and apt sources inside the image

- `/opt/livingproof/bin/python` holds the Living Proof virtualenv inherited
  from the development image, plus livingproof-sim-gazebo from the gazebo
  dependency group in pyproject.toml and uv.lock. Update it with
  uv lock --upgrade-package livingproof-sim-gazebo. The virtualenv enables
  system site packages, while remaining first on the module search path.
- `/usr/bin/python3` holds the system Gazebo Python bindings (`gz.math7`,
  `gz.sim8`), matching `livingproof-sim-gazebo`'s `--system-site-packages`
  installation instructions.
- Matching `livingproof-sim-gazebo`, `/etc/apt/sources.list.d/ubuntu.sources`
  remains pointed at the dated `snapshot.ubuntu.com` snapshot recorded in
  `ubuntu-snapshot.pin`, and `gazebo-stable.list` remains configured for
  `arch=amd64` or `arch=arm64` (matching the image architecture) against the
  live Open Source Robotics Foundation repository.

## Refreshing the Gazebo apt lock

Regenerate both locks in `livingproof-sim-gazebo` using its
`tools/regenerate-ubuntu-lock.sh` (`--arch amd64` and `--arch arm64`), then
copy the updated files here and update the provenance table above in a reviewed
pull request. The pull request checks in `.github/workflows/gazebo-image.yml`
build and verify both native images offline against the latest published
development image before merging.
