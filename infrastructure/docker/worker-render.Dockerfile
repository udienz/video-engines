# syntax=docker/dockerfile:1.7
# The render worker: Piper narration, Remotion with its headless browser, the worker SDK, and the
# render adapter. Build context is the repository root. Everything a render needs is fetched at
# build time, because the worker runs on a network without a route outside.
# Python packages come from uv.lock, Node packages from the Remotion project's package-lock.json,
# and the voice from a pinned revision with checksums.

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm
ARG NODE_IMAGE=node:22-bookworm-slim
ARG VOICE_URL=https://huggingface.co/rhasspy/piper-voices/resolve/670c4b326e8dfbdbbe6c14a9c5f56d4bb93dcd05/id/id_ID/news_tts/medium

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
RUN uv sync --locked --no-dev --no-editable --package ve-worker-render --extra voice

FROM ${NODE_IMAGE} AS node

FROM ${PYTHON_IMAGE} AS remotion
# The libraries Remotion's headless Chrome needs, the font the layout names, and FFmpeg, which
# prepares stock video clips of a version 3 bundle (docs/architecture/render-bundle.md).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg fonts-dejavu-core libasound2 libatk-bridge2.0-0 libatk1.0-0 libcairo2 libcups2 \
        libdbus-1-3 libgbm1 libnss3 libpango-1.0-0 libxcomposite1 libxdamage1 libxfixes3 \
        libxkbcommon0 libxrandr2 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
WORKDIR /opt/remotion
COPY workers/render/remotion/package.json workers/render/remotion/package-lock.json ./
RUN npm ci --no-audit --no-fund && node_modules/.bin/remotion browser ensure && npm cache clean --force
COPY workers/render/remotion/src ./src

FROM remotion
ARG VOICE_URL
ADD --checksum=sha256:ed8f02aa593f7af6b19acbdb8142e0da0dd72f46194eb33d38e0eb10a52597e8 --chmod=0444 \
    ${VOICE_URL}/id_ID-news_tts-medium.onnx /opt/voices/id_ID-news_tts-medium.onnx
ADD --checksum=sha256:1ef677072668a5e172e0759b1d3871f129009d1167f093325a17607f7add5ad7 --chmod=0444 \
    ${VOICE_URL}/id_ID-news_tts-medium.onnx.json /opt/voices/id_ID-news_tts-medium.onnx.json
# A checkout made with a strict umask must still be readable by the unprivileged user.
RUN chmod -R a+rX /opt/remotion/package.json /opt/remotion/package-lock.json /opt/remotion/src \
    && chmod 0755 /opt/voices \
    && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve \
    && install -d -o ve /var/lib/video-engines/artifacts \
        /var/lib/video-engines/artifacts/staging /var/lib/video-engines/artifacts/objects \
        /var/lib/video-engines/scratch \
        /opt/remotion/node_modules/.cache
COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:${PATH} \
    HOME=/tmp \
    PYTHONUNBUFFERED=1 \
    VE_RENDER_REMOTION_DIR=/opt/remotion \
    VE_STORAGE_DIR=/var/lib/video-engines/artifacts \
    VE_SCRATCH_DIR=/var/lib/video-engines/scratch
USER ve
CMD ["python", "-m", "ve_worker_render"]
