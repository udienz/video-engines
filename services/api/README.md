# API

Application API boundary. Own request validation, authentication/authorization integration, API versioning, and orchestration of domain operations. Do not embed long-running media execution in request handlers.


For the MVP, Cloudflare Access Free authenticates one provisioned project-owner account through Google OIDC. The API must validate the Cloudflare Access JWT at a trusted boundary (signature, issuer, audience, and expiry) and must not trust arbitrary client-supplied identity headers. Keep identity and authorization integration behind this API boundary so future multi-user support remains possible, but do not build user administration, RBAC, invitations, channel ownership, or delegation flows yet. The origin must not be directly accessible around Access; prefer Cloudflare Tunnel. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).
