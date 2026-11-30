# Dashboard

Planned web dashboard for editorial intake visibility, production monitoring, asset/QC review, approvals, node health, and publishing status. It consumes the API; it must not become a second source of operational truth.

The MVP dashboard supports two access paths: direct access from the trusted LAN, and remote access through Cloudflare Tunnel + Cloudflare Access Free with Google OIDC. Both paths require authentication; the LAN route is not an authentication bypass. Do not expose the dashboard through public port forwarding. The local authentication mechanism must be selected and tested before LAN-direct access is enabled. Defer user management, role administration, invitations, per-channel ownership, and delegation UI. Keep identity/access enforcement at the trusted API or gateway boundary. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
