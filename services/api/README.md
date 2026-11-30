# API

Application API boundary. Own request validation, authentication/authorization integration, API versioning, and orchestration of domain operations. Do not embed long-running media execution in request handlers.


For the MVP, the application authenticates both LAN and remote sessions through the existing `udienz/auth` authentik OIDC provider, using a dedicated Video Engines OIDC client and its own application session. Remote requests additionally pass Cloudflare Access Free, configured as a separate OIDC client against the same authentik issuer; validate the Access JWT (signature, issuer, audience, and expiry) at a trusted boundary. Direct LAN requests bypass Cloudflare Access but MUST NOT bypass application authentication. Do not trust arbitrary client-supplied identity headers; accept identity assertions only from trusted, validated proxies. Keep identity integration behind this API boundary; defer user administration, RBAC, invitations, channel ownership, and delegation. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
