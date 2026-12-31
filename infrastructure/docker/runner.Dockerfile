# The Studio runner: the part that writes a video (docs: runner/README.md).
# Build context is the repository root.
#
# Two users keep the Studio token away from the agent: the container's root user holds the token and
# runs run-runner.sh, and every agent session runs as `ve-editor`, which cannot read it. The
# container drops every capability it does not need and cannot gain new ones.
ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm
ARG NODE_IMAGE=node:22-bookworm-slim

FROM ${PYTHON_IMAGE} AS bundle
ARG VE_IMAGE_TAG=local
WORKDIR /src
COPY runner ./runner
COPY scripts/build_runner_bundle.py ./scripts/build_runner_bundle.py
# Fails when a vendored file no longer matches runner/provenance.json.
RUN python3 scripts/build_runner_bundle.py --out /dist --version "${VE_IMAGE_TAG}" \
    && mkdir /bundle && tar -xzf /dist/runner-bundle-*.tar.gz -C /bundle

FROM ${NODE_IMAGE}
# Map zoom scenes (runner/scripts/map_zoom.py) need FFmpeg, numpy, OpenCV, Pillow and rasterio.
# The agent CLI is pinned: a session follows a prompt that was tested with this release.
ARG OPENCODE_VERSION=1.19.6
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        acl ca-certificates ffmpeg fonts-dejavu-core git python3 python3-jsonschema \
        python3-numpy python3-opencv python3-pil python3-rasterio python3-yaml util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && npm install --global --no-audit --no-fund "opencode-ai@${OPENCODE_VERSION}" \
    && npm cache clean --force \
    && useradd --system --create-home --home-dir /var/lib/ve-editor --shell /usr/sbin/nologin ve-editor \
    && install -d -m 0750 -o root -g root /var/lib/ve-runner /var/lib/ve-runner/runs
COPY --from=bundle /bundle /opt/ve-runner
COPY infrastructure/docker/runner-entrypoint.sh /opt/ve-runner-entrypoint.sh
RUN chmod 0755 /opt/ve-runner-entrypoint.sh /opt/ve-runner/run-runner.sh

# HOME is the editor's, so the CLI keeps its state there even though the loop runs as root.
ENV HOME=/var/lib/ve-editor \
    RUNNER_BUNDLE=/opt/ve-runner \
    RUN_ROOT=/var/lib/ve-runner/runs \
    PYTHON=/usr/bin/python3 \
    OPENCODE_BIN=/usr/local/bin/opencode \
    RUN_AS="setpriv --reuid=ve-editor --regid=ve-editor --init-groups" \
    EDITOR_USER=ve-editor
ENTRYPOINT ["/opt/ve-runner-entrypoint.sh"]
