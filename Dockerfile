# SPDX-License-Identifier: Apache-2.0
# Installed package only; no source checkout, Task or runtime network requirement.
ARG PYTHON_IMAGE=python:3.12.12-slim-bookworm
ARG TASK_VERSION=3.54.0
ARG GH_VERSION=2.108.0
FROM ${PYTHON_IMAGE} AS python-base

FROM ghcr.io/astral-sh/uv:0.13.15 AS uv-tools

FROM node:24.23.0-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS node-tools

FROM python-base AS packaging
COPY --from=uv-tools /uv /uvx /usr/local/bin/
ARG APT_MIRROR=
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh git ca-certificates curl
ARG TASK_VERSION
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-task.sh,target=/tmp/install-task.sh sh /tmp/install-task.sh
COPY --chmod=755 docker/dev-ca-env.sh docker/dev-entrypoint.sh /usr/local/bin/
ENV UV_PROJECT_ENVIRONMENT=/tmp/package-venv UV_CACHE_DIR=/tmp/package-cache
WORKDIR /workspace/livingproof
ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]

FROM python-base AS runtime
ARG VERSION
LABEL org.opencontainers.image.source="https://github.com/Living-Proof-Labs/livingproof"
LABEL org.opencontainers.image.version="${VERSION}"
# run.json provenance.image.version (livingproof-verifier) reads this. ARG VERSION is declared
# above in this stage, so it is in scope. The reference, LIVINGPROOF_IMAGE_REF, is only known to
# whatever starts the container, which passes it in (image_cli_shim.sh).
ENV LIVINGPROOF_IMAGE_VERSION=${VERSION}
# OSMesa lets the verifier's MuJoCo simulator render offscreen with no display or GPU,
# as the verifier's hallway image did. Same apt script as the development stage, without
# the build CA secret: the published runtime stage carries no CA or secret handling.
ARG APT_MIRROR=
RUN --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh libosmesa6
ENV MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa
# Reuse the pinned build tool and staged wheels via bind mounts without adding
# a wheel layer to the runtime image. Keep pip in the venv for explicit plugin commands.
RUN --mount=from=uv-tools,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=dist/wheels,target=/tmp/wheels \
    python -m venv /opt/livingproof \
    && uv pip install --offline --no-cache --python /opt/livingproof/bin/python \
       --no-index --find-links=/tmp/wheels "livingproof==${VERSION}" \
       -r /tmp/wheels/image-requirements.txt \
    && /opt/livingproof/bin/python -m lpl_g1.runtime /opt/livingproof-g1 \
    && LIVINGPROOF_UNITREE_G1_ROOT=/opt/livingproof-g1 /opt/livingproof/bin/python -c 'from lpl_g1.robot import make_robot; make_robot().model()' \
    && chmod -R a+rX /opt/livingproof-g1 \
    && LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 /opt/livingproof/bin/python -m lpl_go1.prepare \
    && LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 /opt/livingproof/bin/python -c 'from lpl_go1.robot import make_robot; make_robot().model()' \
    && /opt/livingproof/bin/python -m lpl_t1.runtime /opt/livingproof-robots/booster-t1 --fetch --group playground --group menagerie \
    && LIVINGPROOF_BOOSTER_T1_ROOT=/opt/livingproof-robots/booster-t1 /opt/livingproof/bin/python -c 'from lpl_t1.robot import make_robot; make_robot().model()' \
    && chmod -R a+rX /opt/livingproof-robots
# The preparation above is in the install layer: livingproof-unitree-g1>=5.6.17 bundles its
# checksum-verified model, policy, and pins in the wheel and materializes them offline outside
# site-packages. Materialize the provider's derived MJCF before either image is used read-only.
ENV LIVINGPROOF_UNITREE_G1_ROOT=/opt/livingproof-g1
# livingproof-unitree-go1>=4.6.14 bundles its checksum-verified assets in the wheel and prepares
# them offline outside site-packages (livingproof-unitree-go1#283). T1 still fetches pinned assets
# with --fetch. Both ship prepared with the derived MJCF, readable by any user and usable
# read-only, apart from /opt/livingproof-go1 and /opt/livingproof-booster-t1, which the robot
# repositories' system-test overlays create fresh for their own wheels.
ENV LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 \
    LIVINGPROOF_BOOSTER_T1_ROOT=/opt/livingproof-robots/booster-t1
ENV PATH="/opt/livingproof/bin:${PATH}"
WORKDIR /data
ENTRYPOINT ["livingproof"]
CMD ["--help"]

# One development image for every repository (#193): Ubuntu 24.04 with ROS 2 Jazzy and
# Python 3.12. Slow-changing tools come first and the Living Proof libraries last, so a
# library bump rebuilds only the final layer. The runtime image above stays slim.
# ROS 2 Jazzy is the base; run `. /opt/ros/jazzy/setup.bash` to put it on the path.
FROM ros:jazzy-ros-base-noble@sha256:87607f86c5b50042f4f0c966554e0e0b8ebf31b95834b7fd37855a81995be363 AS development
LABEL org.opencontainers.image.source="https://github.com/Living-Proof-Labs/livingproof"
COPY --from=uv-tools /uv /uvx /usr/local/bin/
# The base image's packages.ros.org source is disabled first (#199): these steps and the
# consumers' own `apt-get update` need only Ubuntu packages, so neither depends on
# packages.ros.org. docker/install-build-tools.sh bounds and retries every apt call and
# stops on a failed index download; it never switches mirrors. Behind a
# TLS-intercepting proxy, the optional BuildKit secret `ca` is appended to the system
# bundle for apt only, in a temporary file that is removed before the layer is written.
# Without the secret apt runs unchanged.
ARG APT_MIRROR=
# The tool layers below are reused from the last release's image (#203). TOOLS_EPOCH, the UTC
# year-month set by the release workflow, is in scope for every step below, so a new month
# misses the cache and those layers rebuild from the current Ubuntu archive, picking up its
# security updates, at most once a month.
ARG TOOLS_EPOCH=
RUN --mount=type=bind,source=docker/disable-ros-apt.sh,target=/tmp/disable-ros-apt.sh sh /tmp/disable-ros-apt.sh
# Base tools and EGL. OSMesa stays the default MuJoCo renderer, as in the runtime image;
# MUJOCO_GL=egl selects EGL (Mesa's software device when there is no GPU).
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh bash ca-certificates curl git dpkg-dev python3-venv libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libopengl0 libgbm1 libosmesa6
ENV MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa
# Task CLI, installed from its checksummed GitHub release.
ARG TASK_VERSION
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-task.sh,target=/tmp/install-task.sh sh /tmp/install-task.sh
# GitHub CLI, installed from its checksummed GitHub release. release-action's recovery and draft
# release steps call gh inside this image.
ARG GH_VERSION
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-gh.sh,target=/tmp/install-gh.sh sh /tmp/install-gh.sh
# The mcap CLI, pinned by version and by the sha256 the release publishes per architecture.
ARG MCAP_CLI_VERSION=0.4.0
ARG MCAP_CLI_SHA256_AMD64=3ace13bc8f0273c69742f25695f7f2df84aed57ddd7c36d5f9a59561dc719fb1
ARG MCAP_CLI_SHA256_ARM64=94fd84e40ed1593205caf9b9ccee863181256a2fe1ad051ee55d31b4d1b4aca7
RUN --mount=type=secret,id=ca,required=false set -eu; \
    if [ -s /run/secrets/ca ]; then export CURL_CA_BUNDLE=/run/secrets/ca; fi; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in amd64) sha="$MCAP_CLI_SHA256_AMD64";; arm64) sha="$MCAP_CLI_SHA256_ARM64";; *) echo "no mcap CLI pin for $arch" >&2; exit 1;; esac; \
    curl --connect-timeout 15 --max-time 120 --retry 4 --retry-all-errors --retry-delay 10 -fsSL -o /tmp/mcap \
      "https://github.com/foxglove/mcap/releases/download/releases%2Fmcap-cli%2Fv${MCAP_CLI_VERSION}/mcap-linux-${arch}"; \
    echo "${sha}  /tmp/mcap" | sha256sum -c -; \
    install /tmp/mcap /usr/local/bin/mcap; rm -f /tmp/mcap
# Chromium runtime libraries (the browser itself is not installed).
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libatspi2.0-0t64 libcairo2 libcups2t64 libdbus-1-3 libdrm2 libglib2.0-0t64 libnspr4 libnss3 libpango-1.0-0 libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxkbcommon0 libxrandr2
# Node and the npm it ships with, from the same pinned upstream image (#191).
COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=node-tools /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
# jq (#192).
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh jq
# Runtime certificate for uv, git and Python builds. Exported only when the
# mounted PEM contains a certificate. The mount is outside the system
# certificate directory. This is separate from the BuildKit secret `ca`, which
# applies only to the image build (apt above).
COPY docker/dev-ca-env.sh docker/dev-entrypoint.sh /usr/local/bin/
COPY docker/livingproof-ca.sh /etc/profile.d/livingproof-ca.sh
RUN chmod 755 /usr/local/bin/dev-ca-env.sh /usr/local/bin/dev-entrypoint.sh \
 && chmod 644 /etc/profile.d/livingproof-ca.sh
# Ubuntu images ship the user `ubuntu` with uid 1000; the devcontainer user takes that uid.
RUN userdel --remove ubuntu && useradd --create-home --uid 1000 --shell /bin/bash vscode
RUN mkdir -p /opt/livingproof-dev /run/livingproof \
 && chmod 1777 /opt/livingproof-dev && chmod 755 /run/livingproof
ENV UV_PROJECT_ENVIRONMENT=/opt/livingproof-dev/venv UV_CACHE_DIR=/tmp/livingproof-uv-cache
WORKDIR /workspace/livingproof
# Living Proof libraries last: the same staged wheel set as the runtime image, in their own
# virtualenv on the image's Python. Bind-mounted, so the wheels add no layer of their own.
# The G1 offline asset preparation stays in this same layer, so a library bump still rebuilds
# only this step. Keep pip in the venv for the explicit plugin-management commands.
ARG VERSION
LABEL org.opencontainers.image.version="${VERSION}"
# run.json provenance.image.version (livingproof-verifier) reads this. ARG VERSION is declared
# above in this stage, so it is in scope. The reference, LIVINGPROOF_IMAGE_REF, is only known to
# whatever starts the container, which passes it in (image_cli_shim.sh).
ENV LIVINGPROOF_IMAGE_VERSION=${VERSION}
RUN --mount=type=bind,source=dist/wheels,target=/tmp/wheels \
    python3 -m venv /opt/livingproof \
    && uv pip install --offline --no-cache --python /opt/livingproof/bin/python \
       --no-index --find-links=/tmp/wheels "livingproof==${VERSION}" \
       -r /tmp/wheels/image-requirements.txt \
    && /opt/livingproof/bin/python -m lpl_g1.runtime /opt/livingproof-g1 \
    && LIVINGPROOF_UNITREE_G1_ROOT=/opt/livingproof-g1 /opt/livingproof/bin/python -c 'from lpl_g1.robot import make_robot; make_robot().model()' \
    && chmod -R a+rX /opt/livingproof-g1 \
    && LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 /opt/livingproof/bin/python -m lpl_go1.prepare \
    && LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 /opt/livingproof/bin/python -c 'from lpl_go1.robot import make_robot; make_robot().model()' \
    && /opt/livingproof/bin/python -m lpl_t1.runtime /opt/livingproof-robots/booster-t1 --fetch --group playground --group menagerie \
    && LIVINGPROOF_BOOSTER_T1_ROOT=/opt/livingproof-robots/booster-t1 /opt/livingproof/bin/python -c 'from lpl_t1.robot import make_robot; make_robot().model()' \
    && chmod -R a+rX /opt/livingproof-robots
ENV LIVINGPROOF_UNITREE_G1_ROOT=/opt/livingproof-g1
# livingproof-unitree-go1>=4.6.14 bundles its checksum-verified assets in the wheel and prepares
# them offline outside site-packages (livingproof-unitree-go1#283). T1 still fetches pinned assets
# with --fetch. Both ship prepared with the derived MJCF, readable by any user and usable
# read-only, apart from /opt/livingproof-go1 and /opt/livingproof-booster-t1, which the robot
# repositories' system-test overlays create fresh for their own wheels.
ENV LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-robots/unitree-go1 \
    LIVINGPROOF_BOOSTER_T1_ROOT=/opt/livingproof-robots/booster-t1
ENV PATH="/opt/livingproof-dev/venv/bin:/opt/livingproof/bin:${PATH}"
USER vscode
ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]
CMD ["sleep", "infinity"]

# Preserve the default runtime target for ordinary Docker builds.
FROM runtime AS final
