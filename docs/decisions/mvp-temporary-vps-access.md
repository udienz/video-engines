# Temporary VPS Access Without Cloudflare Access

- Status: Accepted, temporary
- Decision date: 2026-12-01
- Scope: the interim deployment on a VPS, until the homelab mini PC is ready
- Exception to: [MVP Identity and Access Model](mvp-identity-access-model.md) (remote access passes Cloudflare Access)

## Context

The mini PC is not ready, so we run the control plane on a VPS behind the Cloudflare DNS proxy. Cloudflare Zero Trust asks for a payment method even on its free plan, and we are not adding one, so we have no Cloudflare Access.

## Decision

We chose to publish the owner API through nginx on the VPS, protected by the application's own authentik login only.

- Only `/api/v1/owner/` is forwarded ([example site](../../infrastructure/networking/nginx-owner-api.conf.example)). Intake, assets, the Worker Gateway, health, and metrics are not reachable from outside.
- nginx forwards straight to the API's loopback port. It removes the remote-access marker and sets the client address, and it rate limits each client.
- The Cloudflare Access settings are optional. Both are set or both are empty. A request that carries the remote-access marker is still refused when they are empty, so the tunnel listener on port 8444 does not open.
- Both OIDC redirect URI settings hold the public callback URL.

## Consequences

- One gate instead of two: anyone on the Internet can reach the login routes. Owner routes still need an authentik sign-in by the configured `sub`, an application session, and the Origin and CSRF checks on writes.
- The origin is reachable without Cloudflare. The same application checks apply there.
- The deployment uses the development Compose file. It is a trial, not a production setup, and holds no data we cannot lose.

## Update, 2026-12-02: the dashboard through Caddy

We decided to serve the dashboard on this VPS too. nginx still terminates TLS and now forwards to Caddy's loopback listener instead of the API port. That listener routes only the static dashboard files and `/api/v1/owner/`; intake, assets, the Worker Gateway, health, and metrics stay unreachable from outside.

The new public surface is the dashboard files. They hold no data and no credential, and everything they show needs the owner session. nginx limits the sign-in routes tightly and the rest generously, because a signed-in dashboard polls.

## Update, 2026-12-03: intake and assets

A later decision lets a host forward intake and asset upload as well ([Intake Reachable from Outside](mvp-public-intake.md)). The other routes listed above stay unreachable.

## Revisit trigger

When the mini PC is ready: remove the nginx site and this VPS deployment. LAN access there needs no Cloudflare Access. Remote access follows the accepted identity model, and needs a new decision if we still cannot use Zero Trust.
