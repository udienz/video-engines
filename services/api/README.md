# API

Application API boundary. Own request validation, authentication/authorization integration, API versioning, and orchestration of domain operations. Do not embed long-running media execution in request handlers.


For the MVP, the application authenticates both LAN and remote sessions through the existing `udienz/auth` authentik OIDC provider, using a dedicated Video Engines OIDC client and its own application session. Remote requests additionally pass Cloudflare Access Free, configured as a separate OIDC client against the same authentik issuer; validate the Access JWT (signature, issuer, audience, and expiry) at a trusted boundary. Direct LAN requests bypass Cloudflare Access but MUST NOT bypass application authentication. Do not trust arbitrary client-supplied identity headers; accept identity assertions only from trusted, validated proxies. Keep identity integration behind this API boundary; defer user administration, RBAC, invitations, channel ownership, and delegation. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).

## What is implemented

Port 8000, package `ve_api`: health endpoints, and the submitter's two calls, asset registration and package intake ([Editorial Intake](../../docs/architecture/editorial-intake.md)). The owner's HTTP API and login are not built yet (issues #62 and #44).

| Module | Holds |
|---|---|
| `auth.py` | Bearer authentication of submitter tokens |
| `submitters.py` | `python -m ve_api.submitters`: enroll, rotate, and revoke submitters |
| `routes.py` | `PUT /v1/assets/{sha256}` and `POST /v1/intake` |
| `intake.py` | Decision binding, asset verification, idempotent acceptance |

Configuration: `VE_DATABASE_URL`, the [storage variables](../../docs/architecture/artifact-storage.md#configuration), `VE_INTAKE_WORKFLOW_KEY`, and `VE_INTAKE_MAX_BODY_BYTES`.

Streaming an upload and hashing assets at intake are storage work, not media execution; they run off the event loop.
