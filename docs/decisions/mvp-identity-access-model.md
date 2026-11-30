# MVP Identity and Access Model

**Status:** Accepted for MVP  
**Decision date:** 2026-11-30  
**Scope:** Initial Video Engines deployment

## Context

The initial deployment is operated by one person. Building a full multi-user administration and approval system now would add complexity without serving an immediate need. At the same time, the platform may eventually be used by multiple people and channels.

## Decision

Adopt a **single-user MVP with a multi-user-ready architectural boundary**.

For the MVP:

- One user account is provisioned for the project owner.
- The project owner is the sole human operator and final owner approver.
- **Cloudflare Access Free** is the external access gateway for the dashboard and other protected web applications.
- **Google OIDC** is the selected identity provider for Cloudflare Access. A Google account is used to authenticate the single project owner; Google Workspace is not required.
- The current Cloudflare Access Free offer is $0 for up to 50 users, so the single-user MVP is within the published allowance. Recheck current plan limits before adding users or relying on additional Zero Trust features.
- The application origin must not be publicly reachable around Cloudflare Access. Prefer Cloudflare Tunnel and restrict direct origin access.
- The API must establish the authenticated principal only from a trusted Cloudflare Access assertion. Validate the Access JWT (signature, issuer, audience, expiry) at the trusted ingress/API boundary; do not trust a client-supplied identity header or email value by itself.
- The application/API should treat the authenticated user as an identity/principal rather than hard-coding business logic around a person's name or email.
- Keep authentication and authorization responsibilities behind clear application boundaries so future expansion does not require redesigning unrelated domains.

Do not build the following in the MVP:

- User invitations or self-service registration
- User/role administration UI
- Multi-user role and permission matrix (RBAC)
- Per-channel owner assignment
- Delegation, owner reassignment, or approval hierarchy
- Multi-user collaboration features

## Cost and plan assumptions

The selected design relies on Cloudflare Access Free and standard Google OIDC integration. It does not require a paid Cloudflare Zero Trust subscription or Google Workspace subscription. Google OAuth client configuration is required. Any optional paid Cloudflare features, paid Google services, or third-party services are outside this decision and must not be introduced without explicit approval.

## Future-ready boundary

The design should avoid assumptions that only one identity can ever exist. Stable internal user/principal identifiers and explicit actor attribution may be used where needed. This is an extensibility boundary, not authorization to build a general identity platform or multi-user feature set now.

Future multi-user support requires a separate design decision covering, at minimum, account lifecycle, roles/permissions, channel ownership, delegation, audit requirements, and recovery procedures.

## Consequences

- MVP authentication and operations remain simple and use the selected Cloudflare Access Free + Google OIDC path.
- Cloudflare Access is the perimeter authentication gate; a second application login screen is not required for the MVP.
- The project owner is the only approver for owner-level decisions during the MVP.
- Religious-content review still requires both a knowledgeable subject-matter reviewer and final approval by the project owner.
- Multi-user ownership and channel-level approval configuration are explicitly deferred.
- No database schema, API endpoint, invitation flow, or RBAC implementation is prescribed by this decision record.

## Revisit trigger

Revisit this decision when another person needs an account, a channel needs a different owner, or responsibility for approval must be delegated. Do not preemptively implement those capabilities before that need is confirmed.
