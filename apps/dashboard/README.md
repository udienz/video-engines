# Dashboard

Planned web dashboard for editorial intake visibility, production monitoring, asset/QC review, approvals, node health, and publishing status. It consumes the API; it must not become a second source of operational truth.

The MVP dashboard supports two access paths: direct access from the trusted LAN, and remote access through Cloudflare Tunnel + Cloudflare Access Free. The dashboard application uses the existing `udienz/auth` authentik OIDC provider on both paths and maintains its own application session. Cloudflare Access uses a separate OIDC client against the same authentik provider as an additional remote perimeter gate. Both paths require application authentication; the LAN route is not an authentication bypass. Do not expose the dashboard through public port forwarding. Defer user management, role administration, invitations, per-channel ownership, and delegation UI. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
