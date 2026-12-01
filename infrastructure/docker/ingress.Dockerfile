# The HTTPS ingress with the built dashboard. Build context is the repository root. Compose mounts
# the Caddyfile over the copy here, so a route change does not need a rebuild.
ARG NODE_IMAGE=node:22.23.5-bookworm-slim
ARG CADDY_IMAGE=caddy:2.11.9-alpine

FROM ${NODE_IMAGE} AS build
ARG PNPM_VERSION=12.17.0
RUN npm install --global "pnpm@${PNPM_VERSION}"
WORKDIR /src
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/dashboard ./apps/dashboard
RUN pnpm install --frozen-lockfile && pnpm --filter @video-engines/dashboard build

FROM ${CADDY_IMAGE}
COPY --from=build /src/apps/dashboard/dist /srv/dashboard
COPY infrastructure/caddy/Caddyfile /etc/caddy/Caddyfile
