# SPDX-License-Identifier: Apache-2.0
# Optional Gazebo Harmonic image built from the released Living Proof development image (#440, #441).
# The shared runtime and development images stay unchanged in the root Dockerfile.
ARG DEVELOPMENT_IMAGE
FROM ${DEVELOPMENT_IMAGE}

ARG VERSION=""
ARG BASE_NAME=""
ARG BASE_DIGEST=""
LABEL org.opencontainers.image.source="https://github.com/Living-Proof-Labs/livingproof"
LABEL org.opencontainers.image.title="livingproof-gazebo"
LABEL org.opencontainers.image.description="Living Proof development image with locked Gazebo Harmonic packages preinstalled (linux/amd64 and linux/arm64)."
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.base.name="${BASE_NAME}"
LABEL org.opencontainers.image.base.digest="${BASE_DIGEST}"

# Run as root only to install the locked Ubuntu snapshot and Open Source Robotics Foundation
# Gazebo packages, then restore the development image's default unprivileged user.
USER root
ARG LPL_APT_DEADLINE=2400
RUN --mount=type=bind,source=.,target=/tmp/gazebo-apt/tools \
    LPL_APT_DEADLINE="${LPL_APT_DEADLINE}" \
    LPL_APT_INSTALL_TIMEOUT="${LPL_APT_DEADLINE}" \
    bash /tmp/gazebo-apt/tools/install-gazebo-apt.sh
# Install the Gazebo adapter locked in uv.lock, only into this image variant.
# Use the locked version and hash from the package index so provenance records
# the adapter as part of the image.
# Enable system site packages to expose gz.math7 and gz.sim8 while /opt/livingproof
# keeps precedence over Ubuntu's older protobuf package.
RUN --mount=type=bind,source=gazebo-requirements.txt,target=/tmp/gazebo-requirements.txt \
    set -eu; \
    /opt/livingproof/bin/python -m pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes -r /tmp/gazebo-requirements.txt; \
    /opt/livingproof/bin/python -m pip check; \
    sed -i 's/^include-system-site-packages = .*/include-system-site-packages = true/' /opt/livingproof/pyvenv.cfg; \
    grep -q '^include-system-site-packages = true$' /opt/livingproof/pyvenv.cfg; \
    chmod -R a+rX /opt/livingproof
USER vscode
