# SPDX-License-Identifier: Apache-2.0
# Installed package only; no source checkout, Task or runtime network requirement.
ARG PYTHON_IMAGE=python:3.12.12-slim-bookworm
FROM ${PYTHON_IMAGE} AS python-base

FROM ghcr.io/astral-sh/uv:0.12.23 AS uv-tools

FROM ghcr.io/living-proof-labs/collaboration-guidelines/tooling:v9.18.6@sha256:04a4fd5906d347844e652cfe8a37386b4c6856e983c7ffc4cb16da7aed121b85 AS task-tools

FROM node:24.23.0-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS node-tools

FROM python-base AS packaging
COPY --from=uv-tools /uv /uvx /usr/local/bin/
COPY --from=task-tools /usr/local/bin/task /usr/local/bin/task
ARG APT_MIRROR=
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh git ca-certificates
COPY --chmod=755 docker/dev-ca-env.sh docker/dev-entrypoint.sh /usr/local/bin/
ENV UV_PROJECT_ENVIRONMENT=/tmp/package-venv UV_CACHE_DIR=/tmp/package-cache
WORKDIR /workspace/livingproof
ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]

FROM python-base AS runtime
ARG VERSION
LABEL org.opencontainers.image.source="https://github.com/Living-Proof-Labs/livingproof"
LABEL org.opencontainers.image.version="${VERSION}"
# OSMesa lets the verifier's MuJoCo simulator render offscreen with no display or GPU,
# as the verifier's hallway image did. Same apt script as the development stage, without
# the build CA secret: the published runtime stage carries no CA or secret handling.
ARG APT_MIRROR=
RUN --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh libosmesa6
ENV MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa
COPY dist/wheels/ /tmp/wheels/
# Reuse the pinned build tool without adding it to the runtime package set.
# Keep pip in the venv for the explicit plugin-management commands.
RUN --mount=from=uv-tools,source=/uv,target=/usr/local/bin/uv \
    python -m venv /opt/livingproof \
    && uv pip install --offline --no-cache --python /opt/livingproof/bin/python \
       --no-index --find-links=/tmp/wheels "livingproof==${VERSION}" \
       -r /tmp/wheels/image-requirements.txt \
    && rm -rf /tmp/wheels
ENV PATH="/opt/livingproof/bin:${PATH}"
WORKDIR /data
ENTRYPOINT ["livingproof"]
CMD ["--help"]

FROM runtime AS development
COPY --from=uv-tools /uv /uvx /usr/local/bin/
COPY --from=task-tools /usr/local/bin/task /usr/local/bin/task
COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node
# Debian sources use HTTPS by default (empty APT_MIRROR = https://deb.debian.org);
# the python base image already ships
# ca-certificates. APT_MIRROR replaces the deb.debian.org origin for both the
# main and security suites (e.g. https://cloudfront.debian.net behind a proxy
# that breaks deb.debian.org). Failed index downloads stop the build.
# Behind a TLS-intercepting proxy, the optional BuildKit secret `ca`
# is appended to the system bundle for apt only, in a
# temporary file that is removed before the layer is written. Readable by _apt,
# which runs the HTTPS downloads. Without the secret apt runs unchanged.
ARG APT_MIRROR=
RUN --mount=type=secret,id=ca,required=false --mount=type=bind,source=docker/install-build-tools.sh,target=/tmp/install-build-tools.sh sh /tmp/install-build-tools.sh bash ca-certificates curl git dpkg-dev
# Runtime certificate for uv, git and Python builds. Exported only when the
# mounted PEM contains a certificate. The mount is outside the system
# certificate directory. This is separate from the BuildKit secret `ca`, which
# applies only to the image build (apt above).
COPY docker/dev-ca-env.sh docker/dev-entrypoint.sh /usr/local/bin/
COPY docker/livingproof-ca.sh /etc/profile.d/livingproof-ca.sh
RUN chmod 755 /usr/local/bin/dev-ca-env.sh /usr/local/bin/dev-entrypoint.sh \
 && chmod 644 /etc/profile.d/livingproof-ca.sh
RUN useradd --create-home --uid 1000 --shell /bin/bash vscode
RUN mkdir -p /opt/livingproof-dev /run/livingproof \
 && chmod 1777 /opt/livingproof-dev && chmod 755 /run/livingproof
ENV UV_PROJECT_ENVIRONMENT=/opt/livingproof-dev/venv UV_CACHE_DIR=/tmp/livingproof-uv-cache
ENV PATH="/opt/livingproof-dev/venv/bin:${PATH}"
WORKDIR /workspace/livingproof
USER vscode
ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]
CMD ["sleep", "infinity"]

# Preserve the default runtime target for ordinary Docker builds.
FROM runtime AS final
