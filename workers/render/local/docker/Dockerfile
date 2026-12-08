# Render image for the HyperFrames and Remotion shot renderers.
# Build context is workers/render/local (run.sh builds it on demand and tags it with a hash
# of the sources, which are baked in). Browsers are downloaded here, at build time, so renders need no network.
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ffmpeg python3 ca-certificates \
      fonts-dejavu-core fonts-noto-core fonts-noto-color-emoji fonts-liberation \
      libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 \
      libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2 libpango-1.0-0 libcairo2 libx11-xcb1 \
 && rm -rf /var/lib/apt/lists/*

# Run as the caller's uid/gid so files written to mounted folders belong to them, and keep HOME private:
# HyperFrames refuses to run code from a cache that other accounts can write to.
ARG UID=1000
ARG GID=1000
RUN userdel -r node 2>/dev/null; groupadd -g ${GID} render \
 && useradd -u ${UID} -g ${GID} -m -d /home/render -s /bin/bash render && chmod 700 /home/render
ENV HOME=/home/render npm_config_update_notifier=false
WORKDIR /home/render

COPY --chown=render:render hyperframes /opt/renderers/hyperframes
COPY --chown=render:render shared /opt/renderers/shared
COPY --chown=render:render remotion/package.json remotion/package-lock.json /opt/renderers/remotion/
USER render
RUN cd /opt/renderers/remotion && npm ci --no-audit --no-fund
COPY --chown=render:render remotion/render.mjs remotion/tsconfig.json /opt/renderers/remotion/
COPY --chown=render:render remotion/src /opt/renderers/remotion/src

# Same pin as render_shots.py (VERSION). `browser ensure` downloads the Chrome that HyperFrames drives;
# Remotion keeps its own copy under node_modules/.remotion.
ARG HYPERFRAMES_VERSION=0.10.11
RUN npx --yes hyperframes@${HYPERFRAMES_VERSION} browser ensure \
 && cd /opt/renderers/remotion && npx remotion browser ensure
