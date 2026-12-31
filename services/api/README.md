# API

Application API boundary. Own request validation, authentication/authorization integration, API versioning, and orchestration of domain operations. Do not embed long-running media execution in request handlers.


For the MVP, the application authenticates both LAN and remote sessions through the existing `udienz/auth` authentik OIDC provider, using a dedicated Video Engines OIDC client and its own application session. Remote requests additionally pass Cloudflare Access Free, configured as a separate OIDC client against the same authentik issuer; validate the Access JWT (signature, issuer, audience, and expiry) at a trusted boundary. Direct LAN requests bypass Cloudflare Access but MUST NOT bypass application authentication. The [temporary VPS deployment](../../docs/decisions/mvp-temporary-vps-access.md) runs without Access. Do not trust arbitrary client-supplied identity headers; accept identity assertions only from trusted, validated proxies. Keep identity integration behind this API boundary; defer user administration, RBAC, invitations, channel ownership, and delegation. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md) and [Owner Access Runbook](../../docs/runbooks/owner-access.md).

## What is implemented

Port 8000, package `ve_api`: health endpoints, submitter asset registration/package intake ([Editorial Intake](../../docs/architecture/editorial-intake.md)), owner OIDC session routes, and the [Owner API](../../docs/architecture/owner-api.md) for authoring, operations, QC review, approval, and publishing handoff.

| Module | Holds |
|---|---|
| `auth.py` | Bearer authentication of submitter tokens |
| `owner_auth.py` | Authentik OIDC login, PKCE, session authentication, CSRF and Access JWT validation |
| `submitters.py` | `python -m ve_api.submitters`: enroll, rotate, and revoke submitters |
| `routes.py` | Submitter and owner HTTP routes; `/v1/owner/workflows` supports draft authoring, publish, rollback, and instances |
| `operations.py` | Owner views and actions: productions, tasks, workers, artifacts, audit, review, approval, handoff |
| `support_report.py` | `GET /v1/owner/support-report` (owner only): codes, counts and states for whoever helps; built from an allow list |
| `intake.py` | Decision binding, asset verification, idempotent acceptance |
| `footage.py` | Submitter routes of the [footage service](../../docs/architecture/footage-service-contract.md): request, result, candidate download |

The [Studio](../../docs/architecture/studio.md) routes live in the `studio/` package; `studio/external.py` and `studio/external_routes.py` take [editorial packages from outside agents](../../docs/architecture/editorial-submission.md).

`python -m ve_api.workflows publish --key <key> --file <path or ->` publishes a definition file as the owner ([runbook](../../docs/runbooks/production-intake.md)).

Configuration: `VE_DATABASE_URL`, [storage variables](../../docs/architecture/artifact-storage.md#configuration), `VE_INTAKE_WORKFLOW_KEY`, `VE_INTAKE_MAX_BODY_BYTES`, and the OIDC/Cloudflare variables documented in the [Owner Access Runbook](../../docs/runbooks/owner-access.md). The authentik client registers separate public and LAN callback URIs; login chooses the matching callback host so the resulting session stays on that access path.

The generated OpenAPI document is served at `/openapi.json`. Owner mutations require `Origin` equal to `VE_OWNER_PUBLIC_ORIGIN` and an `X-CSRF-Token` obtained from `GET /v1/owner/session`; draft updates and publish requests require `If-Match` with the draft revision ETag. `If-Match: *` creates a draft only when one does not exist.

Streaming an upload and hashing assets at intake are storage work, not media execution; they run off the event loop.
