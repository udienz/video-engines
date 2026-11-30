# API

Application API boundary. Own request validation, authentication/authorization integration, API versioning, and orchestration of domain operations. Do not embed long-running media execution in request handlers.


For the MVP, remote requests use Cloudflare Access Free with Google OIDC; validate the Access JWT (signature, issuer, audience, and expiry) at a trusted boundary. Direct LAN requests bypass Cloudflare Access but MUST still authenticate the project owner through an approved local identity boundary before protected API operations. Do not trust arbitrary client-supplied identity headers; only accept identity assertions from trusted, validated proxies. Keep identity integration behind this API boundary so future multi-user support remains possible, but defer user administration, RBAC, invitations, channel ownership, and delegation. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
