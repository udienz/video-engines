# Owner API

- Status: Implemented for issues [#62](https://github.com/udienz/video-engines/issues/62) and [#45](https://github.com/udienz/video-engines/issues/45)
- Code: [`ve_api.routes`](../../services/api/src/ve_api/routes.py) (authoring), [`ve_api.operations`](../../services/api/src/ve_api/operations.py) (operations and the approval gate)
- Authentication: [Owner Access](../runbooks/owner-access.md)

Paths are as the API serves them; the ingress adds the `/api` prefix. Every route except login and callback needs the owner session. Writes also need `Origin` and `X-CSRF-Token`. The full schema is at `/openapi.json`.

| Route | Does |
|---|---|
| `POST /v1/owner/workflows`, `GET /v1/owner/workflows` | Create and list workflows |
| `GET`/`PUT /v1/owner/workflows/{id}/draft` | Read and save the draft (`ETag`, `If-Match`) |
| `POST .../publish`, `GET .../versions`, `POST .../rollback`, `POST .../instances` | [Workflow engine](workflow-engine.md) operations |
| `GET /v1/owner/summary` | Counts of active, waiting, and held work and online workers; storage readiness; the last scheduler pass |
| `GET /v1/owner/settings` | The effective settings, read only |
| `GET /v1/owner/instances`, `GET /v1/owner/instances/{id}` | Productions with title, output size, and current task (`active=true` keeps what is unfinished or awaits a decision); their task graph |
| `GET /v1/owner/tasks`, `GET /v1/owner/tasks/{id}` | Tasks (for example `state=HOLD`), attempts, inputs, outputs |
| `POST /v1/owner/tasks/{id}/retry`, `.../cancel`, `POST /v1/owner/instances/{id}/cancel` | [Task execution](task-execution.md) controls. A retry needs a reason |
| `GET /v1/owner/workers`, `GET /v1/owner/artifacts` | Workers with online state, heartbeat times, and fresh CPU and memory telemetry; artifact records |
| `GET /v1/owner/artifacts/{id}/content` | The bytes of a promoted artifact, with `Range` |
| `GET /v1/owner/audit` | Audit events, filterable by entity, each traced to its production when it has one |
| `GET /v1/owner/reviews`, `POST /v1/owner/approvals`, `POST /v1/owner/publications` | [QC review, approval, and handoff](qc-and-approval.md) |

Errors use the shared shape with a stable `code`. Lists are pages of at most 100 items; `next` is the `before` value of the following page. Workflows, productions, tasks, and reviews are limited to the workflows the signed-in owner created. Workers, artifacts, and audit events are installation-wide, which is right for a single owner only.

Task responses list the `actions` the engine allows, so clients do not copy the state rules. `server_time` lets a client compute heartbeat age without trusting its own clock.

Artifact content is shown inline only for a fixed list of video, audio, and image types. Everything else downloads as `application/octet-stream`, because the stored media type comes from a worker or a submitter. Responses carry `nosniff` and a sandbox content security policy.
