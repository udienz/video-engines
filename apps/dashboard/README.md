# Dashboard

Planned web dashboard for editorial intake visibility, production monitoring, asset/QC review, approvals, node health, and publishing status. It consumes the API; it must not become a second source of operational truth.

The MVP dashboard is protected by Cloudflare Access Free with Google OIDC and is operated by one project owner. Do not add a separate dashboard login screen or user management, role administration, invitations, per-channel ownership, or delegation UI until multi-user support is explicitly approved. Keep the dashboard consuming trusted identity/access context through the API rather than implementing a separate authorization system. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
