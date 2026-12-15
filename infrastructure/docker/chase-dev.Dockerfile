# Opt-in development renderer. The base supplies Libra, Chromium and the worker SDK.
FROM video-engines/worker-render:dev
USER root
WORKDIR /opt/chase
COPY workers/render/local/remotion/package*.json ./
RUN npm ci --no-audit --no-fund && ln -s /opt/remotion/node_modules/.remotion node_modules/.remotion
RUN install -d -o ve node_modules/.cache
COPY workers/render/local/remotion/src/prototype ./src/prototype
COPY workers/render/local/remotion/src/Caption.tsx ./src/Caption.tsx
COPY workers/render/local/shared/frame-state.js /opt/shared/frame-state.js
COPY workers/render/src/ve_worker_render /opt/chase/ve_worker_render
ENV VE_RENDER_NODE_MODULES=/opt/chase/node_modules PYTHONPATH=/opt/chase
USER ve
