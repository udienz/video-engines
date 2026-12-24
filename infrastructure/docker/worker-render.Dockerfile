# syntax=docker/dockerfile:1.7
# The render worker: Piper narration, Remotion with its headless browser, optionally HyperFrames with
# its own browser (left out with the build argument WITH_HYPERFRAMES=0), the worker SDK, and the render adapter. Build context is the repository root. Everything a render needs is fetched at
# build time, because the worker runs on a network without a route outside.
# Python packages come from uv.lock, Node packages from the Remotion project's package-lock.json,
# and the voice from a pinned revision with checksums.
# Build argument WITH_F5=1 adds F5-TTS Indonesia v2 (torch for the CPU, pinned packages, and model weights
# from pinned revisions with checksums) and makes it the narrator. See
# docs/decisions/mvp-f5-in-render-worker.md. It adds several GB to the image.
# Build argument WITH_LIBRA=1 adds Libra TTS (one model, 16 languages, ONNX on the CPU: pinned packages
# and weights from a pinned revision with checksums, about 1.7 GB). The worker uses it only when
# VE_RENDER_VOICE_ENGINE=libra and a workflow names `engine: libra`.

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm
ARG NODE_IMAGE=node:22-bookworm-slim
ARG WITH_F5=0
ARG WITH_LIBRA=0
ARG LIBRA_URL=https://huggingface.co/Ekam/Libra-TTS/resolve/a29b9e64155bffd08966f180502ca412cb358c92
ARG F5_URL=https://huggingface.co/Eempostor/F5-TTS-INDO-FINETUNE-V2/resolve/ec3e116a9373f83cfc2d53170a72643f596ea6fc
ARG VOCOS_URL=https://huggingface.co/charactr/vocos-mel-24khz/resolve/0feb3fdd929bcd6649e0e7c5a688cf7dd012ef21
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
# F5 packages are pinned in one file and installed without dependency resolution, as tested together.
# torch comes from the CPU index (every version is pinned, so mixing indexes is safe); f5-tts lists packages synthesis does not use, so nothing is resolved.
ARG WITH_F5
RUN if [ "$WITH_F5" = "1" ]; then \
        uv pip install --python /opt/venv/bin/python --no-deps \
            --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \
            -r workers/render/requirements-f5.txt; \
    fi

# Libra's packages: pinned, installed without dependency resolution so numpy and the F5 set stay as they are.
ARG WITH_LIBRA
RUN if [ "$WITH_LIBRA" = "1" ]; then \
        uv pip install --python /opt/venv/bin/python --no-deps -r workers/render/requirements-libra.txt; \
    fi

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
COPY workers/render/remotion/verify-runtime.mjs ./
RUN --mount=type=cache,target=/root/.npm,sharing=locked \
    npm ci --prefer-offline --no-audit --no-fund \
    && node verify-runtime.mjs \
    && node_modules/.bin/remotion browser ensure \
    && chmod 0444 verify-runtime.mjs
COPY workers/render/remotion/src ./src
# Shared React caption component used by the standard renderer.
COPY workers/render/local/remotion/src/Caption.tsx /opt/local/remotion/src/Caption.tsx
COPY workers/render/local/shared/frame-state.js /opt/shared/frame-state.js
# HyperFrames is a second renderer (docs/architecture/render-bundle.md). In by default, because the
# production node enables it and an image without it cannot render there; Compose turns it off for
# development (its browser adds about 150 MB). The browser is fetched now, at build time, to a fixed path, and telemetry is off.
ARG WITH_HYPERFRAMES=1
WORKDIR /opt/hyperframes
COPY workers/render/hyperframes/package.json workers/render/hyperframes/package-lock.json ./
COPY workers/render/hyperframes/template.html workers/render/hyperframes/scene-state.js ./
# HYPERFRAMES_CACHE_DIR decides where the browser goes; PUPPETEER_CACHE_DIR does not (without it the
# browser lands in /root/.cache, which the worker user cannot read). The build fails if the browser
# is not under /opt/hyperframes, and the folder is made readable for that user.
RUN if [ "$WITH_HYPERFRAMES" = "1" ]; then \
        npm ci --no-audit --no-fund \
        && export DO_NOT_TRACK=1 HYPERFRAMES_CACHE_DIR=/opt/hyperframes/chrome \
        && node_modules/.bin/hyperframes browser ensure \
        && ln -s "$(node_modules/.bin/hyperframes browser path)" /opt/hyperframes/chrome-bin \
        && case "$(readlink -f /opt/hyperframes/chrome-bin)" in /opt/hyperframes/chrome/*) ;; *) echo "the HyperFrames browser is outside /opt/hyperframes/chrome" >&2; exit 1 ;; esac \
        && test -x /opt/hyperframes/chrome-bin \
        && chmod -R a+rX /opt/hyperframes/chrome \
        && npm cache clean --force; \
    fi
WORKDIR /opt/remotion

# The isolated production animation worker: its template source and Three.js dependencies are
# installed separately from the general Remotion worker and are selected only by its image target.
FROM remotion AS animation-remotion
WORKDIR /opt/remotion-animation
COPY workers/render/local/remotion/package.json workers/render/local/remotion/package-lock.json ./
RUN npm ci --no-audit --no-fund \
    && node_modules/.bin/remotion browser ensure \
    && npm cache clean --force
COPY workers/render/local/remotion/src ./src

# The F5 files: weights only when WITH_F5=1, an empty stage otherwise.
FROM scratch AS f5-0
FROM scratch AS f5-1
ARG F5_URL
ARG VOCOS_URL
ADD --checksum=sha256:f3571316034300483757dc14a553720bccae86b41dd90e3cdd2c0547390b5b17 --chmod=0444 \
    ${F5_URL}/f5_tts_indo_v2.pt /tts/f5_tts_indo_v2.pt
ADD --checksum=sha256:2a05f992e00af9b0bd3800a8d23e78d520dbd705284ed2eedb5f4bd29398fa3c --chmod=0444 \
    ${F5_URL}/vocab.txt /tts/vocab.txt
ADD --checksum=sha256:f1ee6926766abede745f617f3e9c630d10ac10b768e0cfcb9d056cb0c9093b8d --chmod=0444 \
    ${F5_URL}/ref_reporter.mp3 /tts/ref_reporter.mp3
ADD --checksum=sha256:da9033922f969a47f0c160010226919e59f27761fd5066f3828d46de6650b0fc --chmod=0444 \
    ${VOCOS_URL}/config.yaml /vocos/config.yaml
ADD --checksum=sha256:97ec976ad1fd67a33ab2682d29c0ac7df85234fae875aefcc5fb215681a91b2a --chmod=0444 \
    ${VOCOS_URL}/pytorch_model.bin /vocos/pytorch_model.bin
FROM f5-${WITH_F5} AS f5

# The Libra files: weights only when WITH_LIBRA=1, an empty stage otherwise.
FROM scratch AS libra-0
FROM scratch AS libra-1
ARG LIBRA_URL
ADD --checksum=sha256:d303cca62a64645eab90a33701efeb4a8651bcc1f0cb8a9f1938a8d072a27bab --chmod=0444 \
    ${LIBRA_URL}/config.json /libra/config.json
ADD --checksum=sha256:21cbba93fc2b3723c68db44ba5a8ff1a22a3f7bed34a5adbd5a165e17fff551c --chmod=0444 \
    ${LIBRA_URL}/tokenizer.json /libra/tokenizer.json
ADD --checksum=sha256:b822dfe17a9d52285954a2962a6405805ba8aa24719931e75466c1d5a49bfda5 --chmod=0444 \
    ${LIBRA_URL}/frontend/en_acronyms.txt /libra/frontend/en_acronyms.txt
ADD --checksum=sha256:38bef48d028c75d0a2ac140d5411d90ce4efc58ac9f79a9ccb0506e060f749f3 --chmod=0444 \
    ${LIBRA_URL}/frontend/en_lexicon.tsv /libra/frontend/en_lexicon.tsv
ADD --checksum=sha256:87edf2f08cdb9db1b3632b5004fcb7dd449d364b7c9766967f790985a9cf2cd3 --chmod=0444 \
    ${LIBRA_URL}/frontend/zh_rare_tokens.json /libra/frontend/zh_rare_tokens.json
ADD --checksum=sha256:84dc39a3a7366002b721cc635d0f266dfde9846196f8f95796827b3ca604903e --chmod=0444 \
    ${LIBRA_URL}/onnx/decoder.onnx /libra/onnx/decoder.onnx
ADD --checksum=sha256:a4eecb0ec7842075f8d91e2ae32e62b399f220c334a8e3c63491e2d1a3792fc2 --chmod=0444 \
    ${LIBRA_URL}/onnx/predictor.onnx /libra/onnx/predictor.onnx
ADD --checksum=sha256:5cf29ea9c9ba21937e01f56be683bb6f6cc0e91cb309dd77b44f3925b9ab5eba --chmod=0444 \
    ${LIBRA_URL}/onnx/talker.onnx /libra/onnx/talker.onnx
FROM libra-${WITH_LIBRA} AS libra

FROM remotion AS runtime
ARG VOICE_URL
ADD --checksum=sha256:ed8f02aa593f7af6b19acbdb8142e0da0dd72f46194eb33d38e0eb10a52597e8 --chmod=0444 \
    ${VOICE_URL}/id_ID-news_tts-medium.onnx /opt/voices/id_ID-news_tts-medium.onnx
ADD --checksum=sha256:1ef677072668a5e172e0759b1d3871f129009d1167f093325a17607f7add5ad7 --chmod=0444 \
    ${VOICE_URL}/id_ID-news_tts-medium.onnx.json /opt/voices/id_ID-news_tts-medium.onnx.json
# A checkout made with a strict umask must still be readable by the unprivileged user.
RUN chmod -R a+rX /opt/remotion/package.json /opt/remotion/package-lock.json /opt/remotion/src /opt/local/remotion /opt/hyperframes /opt/shared \
    && chmod 0755 /opt/voices \
    && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve \
    && install -d -o ve /var/lib/video-engines/artifacts \
        /var/lib/video-engines/artifacts/staging /var/lib/video-engines/artifacts/objects \
        /var/lib/video-engines/scratch \
        /opt/remotion/node_modules/.cache
COPY --from=build /opt/venv /opt/venv
COPY --from=f5 / /opt/f5/
COPY --from=libra / /opt/
RUN chmod -R a+rX /opt/f5 && if [ -d /opt/libra ]; then chmod -R a+rX /opt/libra; fi
ENV PATH=/opt/venv/bin:${PATH} \
    HOME=/tmp \
    PYTHONUNBUFFERED=1 \
    VE_RENDER_REMOTION_DIR=/opt/remotion \
    VE_RENDER_HYPERFRAMES_DIR=/opt/hyperframes \
    HYPERFRAMES_BROWSER_PATH=/opt/hyperframes/chrome-bin \
    HYPERFRAMES_NO_TELEMETRY=1 \
    DO_NOT_TRACK=1 \
    VE_STORAGE_DIR=/var/lib/video-engines/artifacts \
    VE_SCRATCH_DIR=/var/lib/video-engines/scratch
COPY assets/3d-library/asset-manifest.json /opt/video-engines/assets/3d-library/asset-manifest.json

USER ve
CMD ["python", "-m", "ve_worker_render"]

# The isolated animation target remains for older deployments that still start it. The node's
# universal target below is the supported production role.
FROM runtime AS animation
USER root
COPY --from=animation-remotion /opt/remotion-animation /opt/remotion-animation
RUN chmod -R a+rX /opt/remotion-animation \
    && install -d -o ve /opt/remotion-animation/node_modules/.cache
ENV VE_RENDER_REMOTION_DIR=/opt/remotion-animation
USER ve
CMD ["python", "-m", "ve_worker_render"]

# One container for every style: the standard Remotion project gains the animation prototype and
# its caption, so the bundle's schema version picks the composition (RenderAdapter(universal=True))
# and the FFmpeg media tasks run beside them. This is the node's single render role.
FROM runtime AS universal
USER root
COPY workers/render/local/remotion/src/Caption.tsx /opt/remotion/src/Caption.tsx
COPY workers/render/local/remotion/src/prototype /opt/remotion/src/prototype
RUN chmod -R a+rX /opt/remotion/src
USER ve
CMD ["python", "-m", "ve_worker_render"]

# Make universal the default target: a plain `docker build`, a Compose build without `target:`,
# or a release script that forgets `--target universal` now still carries the animation templates.
# The TTS worker uses this same image and ignores the prototype.
FROM universal AS default
