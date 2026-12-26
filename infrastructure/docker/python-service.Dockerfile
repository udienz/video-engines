# One image recipe for every Python service and worker.
#   SERVICE_PACKAGE: uv workspace member to install (ve-api, ve-orchestrator, ve-worker-gateway,
#                    ve-dispatch-agent, ve-worker-dev)
#   SERVICE_MODULE:  module started with `python -m` (ve_api, ve_orchestrator, ve_worker_gateway,
#                    ve_dispatch_agent, ve_worker_dev)
#   EXTRA_APT_PACKAGES: optional Debian packages for the service that needs them (the API installs
#                    ffmpeg so a preview's poster and contact sheet are cut from the render).
# Only the chosen package and its own dependencies are installed, so a worker image holds no
# database or broker client.
# Build context is the repository root.

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
ARG UV_VERSION=0.13.10
RUN pip install --no-cache-dir "uv==${UV_VERSION}"
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY workers ./workers
ARG SERVICE_PACKAGE
RUN test -n "${SERVICE_PACKAGE}" \
    && uv sync --locked --no-dev --no-editable --package "${SERVICE_PACKAGE}"
# The API builds a missing 3D model with the pinned Sculta release (ve_api.studio.sculta, which
# also checks the binary's digest before each use). Every other service gets an empty directory.
ARG SCULTA_VERSION=0.5.1
ARG SCULTA_SHA256=21dab1a66b001a521b266c1b82877d50501f5e684f0ff15185d5ae989104d10d
RUN mkdir /opt/sculta && if [ "${SERVICE_PACKAGE}" = "ve-api" ]; then \
        base="https://github.com/wrong-nebula/sculta" \
        && python -c 'import sys,urllib.request as u; u.urlretrieve(sys.argv[1], "/tmp/sculta.tgz")' \
            "$base/releases/download/v${SCULTA_VERSION}/sculta-linux-x86_64-musl.tar.gz" \
        && echo "${SCULTA_SHA256}  /tmp/sculta.tgz" | sha256sum -c - \
        && tar -xzf /tmp/sculta.tgz -C /opt/sculta sculta \
        && echo "Sculta ${SCULTA_VERSION}, GPL-3.0-or-later, source: $base" > /opt/sculta/NOTICE; \
    fi

FROM ${PYTHON_IMAGE}
# The API opts in to ffmpeg for the stills of a rendered preview; every other service leaves this
# empty and keeps the base image.
ARG EXTRA_APT_PACKAGES=""
RUN if [ -n "${EXTRA_APT_PACKAGES}" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends ${EXTRA_APT_PACKAGES} \
        && rm -rf /var/lib/apt/lists/*; \
    fi
# Mount points of the artifact store and local scratch. A new named volume copies their owner.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve \
    && install -d -o ve /var/lib/video-engines/artifacts \
        /var/lib/video-engines/artifacts/staging /var/lib/video-engines/artifacts/objects \
        /var/lib/video-engines/scratch
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/sculta /opt/video-engines/sculta
COPY workers/render/remotion/src/three/templates /opt/video-engines/scene-templates
ARG SERVICE_MODULE
ENV PATH=/opt/venv/bin:${PATH} \
    PYTHONUNBUFFERED=1 \
    VE_SERVICE_MODULE=${SERVICE_MODULE} \
    VE_HTTP_HOST=0.0.0.0
COPY assets/3d-library/asset-manifest.json /opt/video-engines/assets/3d-library/asset-manifest.json
# The approved characters the API registers at start (ve_api.visual_assets.humanoids).
COPY assets/humanoid/manifest.json assets/humanoid/*.glb /opt/video-engines/assets/humanoid/
# The reviewed list of the scientific visual library (ve_api.visual_assets.science).
COPY assets/science/catalogue.json /opt/video-engines/assets/science/catalogue.json
# The verified production skills the Studio discovers and the runner bundle follows. The same
# files travel in the runner release, pinned by runner/provenance.json.
COPY runner/content/.claude/skills /opt/video-engines/runner/content/.claude/skills
COPY runner/provenance.json /opt/video-engines/runner/provenance.json
# The checks a Studio session runs on its own files; the API runs the same ones on an external
# submission (ve_api.studio.external).
COPY runner/scripts /opt/video-engines/runner/scripts
COPY runner/schemas /opt/video-engines/runner/schemas
COPY runner/config /opt/video-engines/runner/config
COPY runner/templates /opt/video-engines/runner/templates

USER ve
CMD ["sh", "-c", "exec python -m \"$VE_SERVICE_MODULE\""]
