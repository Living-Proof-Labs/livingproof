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
- **Platform support:** `linux/amd64` only. `livingproof-sim-gazebo` currently
  declares Ubuntu 24.04 (`amd64`) only, its `ubuntu-packages.lock` and
  `regenerate-ubuntu-lock.sh` resolve only `amd64`, and `install-gazebo-apt.sh`
  configures `arch=amd64` for the Open Source Robotics Foundation Gazebo
  repository. Adding `linux/arm64` is tracked in
  [#441](https://github.com/Living-Proof-Labs/livingproof/issues/441).
- **Immutable tags:** Published versions use `<version>-amd64` and `<version>`
  and are never overwritten. No `latest` or moving tag is pushed. If pushing
  `<version>-amd64` succeeds and creating `<version>` fails transiently, a
  retry refuses to overwrite `<version>-amd64` and needs a new version tag.

## Provenance of pinned apt inputs

Copied verbatim from
`Living-Proof-Labs/livingproof-sim-gazebo` at commit
`fd89ad4449ba6a6c7361d254ae3a77ff40e996da`:

| File | SHA-256 |
| --- | --- |
| `ubuntu-snapshot.pin` | `47804b2f0ced3b43cb5c688f88088e12b89966afbf17b9bfdb7edc94efef9190` |
| `ubuntu-packages.lock` | `8e0fe9b68ed4207f038e3fa7c8d8d2b1f982ac732872ffd7e9f0a39c9228ff56` |
| `gazebo.gpg` | `15d0300460e0c9c0efb21fa9770c0bf228988a07d71c4fac985c2161954a25a4` |
| `apt-install.sh` | `ab6ba3298c761be6e7ad1b5619f7c7fe74eea7390833100c2f786acee016f65a` |
| `install-gazebo-apt.sh` | `e4801f177c0cdc1cdbb20b2bf6868255cb0735c42e3b8092e37bc63b16dd9525` |

## Python environments and apt sources inside the image

- `/opt/livingproof/bin/python` holds the Living Proof virtualenv inherited
  unchanged from the development image.
- `/usr/bin/python3` holds the system Gazebo Python bindings (`gz.math7`,
  `gz.sim8`), matching `livingproof-sim-gazebo`'s `--system-site-packages`
  installation instructions.
- Matching `livingproof-sim-gazebo`, `/etc/apt/sources.list.d/ubuntu.sources`
  remains pointed at the dated `snapshot.ubuntu.com` snapshot recorded in
  `ubuntu-snapshot.pin`, and `gazebo-stable.list` remains configured for
  `arch=amd64` against the live Open Source Robotics Foundation repository.

## Refreshing the Gazebo apt lock

Regenerate the lock in `livingproof-sim-gazebo` using its
`tools/regenerate-ubuntu-lock.sh`, then copy the updated files here and update
the provenance table above in a reviewed pull request. The pull request checks
in `.github/workflows/gazebo-image.yml` build and verify the image offline
against the latest published development image before merging.
