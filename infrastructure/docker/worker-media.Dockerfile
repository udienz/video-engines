# Base image for media workers: FFmpeg with VA-API, plus the worker SDK. Build context is the
# repository root. A worker adapter package is added on top of this image (Milestone 6).
#
# The image contains no database or broker client, no privileged setup, and no device. An iGPU is
# granted at run time with a single render node (infrastructure/compose/compose.igpu.yaml), never
# with --privileged or the whole /dev tree (docs/decisions/mvp-worker-runtime.md).
#   SERVICE_PACKAGE: uv workspace member to install; ve-worker-sdk gives the probe command only

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
ARG UV_VERSION=0.11.32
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
ARG SERVICE_PACKAGE=ve-worker-sdk
RUN uv sync --locked --no-dev --no-editable --package "${SERVICE_PACKAGE}"

FROM ${PYTHON_IMAGE}
# vainfo and the Intel media driver let the probe prove hardware encoding; FFmpeg does the work.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg vainfo intel-media-va-driver \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve \
    && install -d -o ve /var/lib/video-engines/artifacts
COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:${PATH} \
    PYTHONUNBUFFERED=1 \
    VE_STORAGE_DIR=/var/lib/video-engines/artifacts
USER ve
CMD ["python", "-m", "ve_worker.profile"]
