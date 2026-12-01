# MVP Identity and Access Model

**Status:** Accepted for MVP  
**Decision date:** 2026-11-30  
**Scope:** Initial Video Engines deployment  
**Temporary exception:** [Temporary VPS Access](mvp-temporary-vps-access.md)

## Context

The initial deployment is operated by one person. Building a full multi-user administration and approval system now would add complexity without serving an immediate need. At the same time, the platform may eventually be used by multiple people and channels.

## Decision

Adopt a **single-user MVP with a multi-user-ready architectural boundary**.

For the MVP:

- One user account is provisioned for the project owner.
- The project owner is the sole human operator and final owner approver.
- **LAN access is direct**: clients on the trusted homelab LAN reach the dashboard through its internal address, without traversing Cloudflare Access.
- **Remote access uses Cloudflare Access Free** as the external access gateway for the dashboard and other protected web applications.
- The existing [`udienz/auth`](https://github.com/udienz/auth) service is the canonical identity provider for Video Engines. It runs **authentik** as the central OpenID Connect (OIDC) provider and identity broker.
- Google remains an upstream sign-in source configured inside authentik. Video Engines and Cloudflare Access must integrate with authentik, not independently configure Google as a second identity provider.
- Register Video Engines as its own OIDC application/provider in authentik, following the same per-application client pattern already documented for the existing web apps. The app exchanges the authorization code and maintains its own application session; use the stable OIDC `sub` as the user key.
- Configure Cloudflare Access to use the existing authentik service as its OIDC identity provider for remote perimeter access. Use a separate OIDC client/provider registration for Cloudflare Access; do not reuse the Video Engines client credentials.
- Both the application and Cloudflare Access use the same authentik identity, allowing authentik SSO to reduce repeated sign-in prompts where browser sessions permit it. These remain separate security gates: Cloudflare Access protects remote entry, while the application session protects application/API functions.
- The current Cloudflare Access Free offer is $0 for up to 50 users, so the single-user MVP is within the published allowance. Recheck current plan limits before adding users or relying on additional Zero Trust features.
- The dashboard must not be exposed through public port forwarding. Remote traffic enters through Cloudflare Tunnel and Cloudflare Access; the origin must not be publicly reachable around that path.
- LAN access is allowed only from the explicitly trusted internal subnet/VLAN through firewall rules. Do not interpret being on the LAN as proof of user identity.
- **Authentication remains mandatory on both paths.** The Video Engines application authenticates the project owner through authentik OIDC on both LAN and remote paths. Remote requests must additionally pass Cloudflare Access; validate its Access JWT (signature, issuer, audience, expiry) at the trusted ingress/API boundary. Direct LAN requests bypass Cloudflare Access but never bypass the application's authentik-backed session. Do not enable unauthenticated LAN access as a shortcut.
- Do not trust arbitrary client-supplied identity headers or email values. Identity headers may be accepted only when inserted by a trusted proxy after validation and when direct clients cannot spoof/bypass that proxy.
- The application/API should treat the authenticated user as an identity/principal rather than hard-coding business logic around a person's name or email.
- Keep authentication and authorization responsibilities behind clear application boundaries so future expansion does not require redesigning unrelated domains.

Do not build the following in the MVP:

- User invitations or self-service registration
- User/role administration UI
- Multi-user role and permission matrix (RBAC)
- Per-channel owner assignment
- Delegation, owner reassignment, or approval hierarchy
- Multi-user collaboration features

## Network access paths

| Path | Route | Authentication | Network control |
|---|---|---|---|
| Trusted LAN | Direct to internal dashboard address → Video Engines application | Video Engines OIDC login through existing authentik service; app maintains its own session | Firewall allowlist to the designated trusted LAN/VLAN |
| Remote | Cloudflare Tunnel → Cloudflare Access → Video Engines application | Cloudflare Access authenticates through authentik OIDC; application also uses its authentik OIDC session; validate Access JWT | No public origin exposure; no direct WAN port forwarding |

The LAN bypass is a routing choice, not an authentication bypass. The application-level authentik login is required on LAN. Cloudflare Access is an additional remote perimeter gate, not the application's sole identity provider.

## Existing identity provider integration

The canonical identity provider is [`udienz/auth`](https://github.com/udienz/auth). Its README documents authentik as the OIDC provider/identity broker, Google as an upstream login source, per-application OIDC clients, confidential clients with PKCE, exact redirect URIs, and `sub` as the stable user key. Follow that repository's current operational documentation rather than duplicating authentik deployment configuration in Video Engines.

Create distinct OIDC client registrations for (1) the Video Engines application and (2) Cloudflare Access. Keep client secrets only in the relevant server-side secret stores; never commit them. Confirm the authentik issuer, client IDs, redirect URIs, logout behavior, and required scopes during implementation planning.

## Cost and plan assumptions

The selected design relies on Cloudflare Access Free and the existing self-hosted authentik service in `udienz/auth`. Google is already configured as an upstream authentik source; Video Engines does not need a separate Google OAuth integration. This decision does not require Google Workspace. Any optional paid Cloudflare features, paid Google services, or third-party services are outside this decision and must not be introduced without explicit approval.

## Future-ready boundary

The design should avoid assumptions that only one identity can ever exist. Stable internal user/principal identifiers and explicit actor attribution may be used where needed. This is an extensibility boundary, not authorization to build a general identity platform or multi-user feature set now.

Future multi-user support requires a separate design decision covering, at minimum, account lifecycle, roles/permissions, channel ownership, delegation, audit requirements, and recovery procedures.

## Consequences

- MVP reuses the existing authentik identity service rather than creating another identity system.
- Cloudflare Access Free is the additional remote perimeter gate and uses authentik as its OIDC identity provider.
- The Video Engines application uses its own authentik OIDC client on both LAN and remote paths; Cloudflare Access assertions are not assumed to exist on direct LAN requests.
- The project owner is the only approver for owner-level decisions during the MVP.
- Religious-content review still requires both a knowledgeable subject-matter reviewer and final approval by the project owner.
- Multi-user ownership and channel-level approval configuration are explicitly deferred.
- No database schema, API endpoint, invitation flow, or RBAC implementation is prescribed by this decision record.

## Revisit trigger

Revisit this decision when another person needs an account, a channel needs a different owner, or responsibility for approval must be delegated. Do not preemptively implement those capabilities before that need is confirmed.
