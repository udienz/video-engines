# Cloudflare Tunnel connector with a shell, so the token can be read from a secret file.
# The upstream image is distroless and accepts the token only as an argument or an environment
# variable; setting it in Compose would show it in `docker inspect` (docs/decisions/mvp-secret-handling.md).
# Here the token is read inside the container, into the environment of cloudflared alone.
FROM cloudflare/cloudflared:2026.11.2 AS cloudflared

FROM debian:13-slim
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/local/bin/cloudflared
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve
USER ve
ENTRYPOINT ["sh", "-c", "TUNNEL_TOKEN=\"$(cat /run/secrets/cloudflare_tunnel_token)\" exec cloudflared tunnel --no-autoupdate run"]
