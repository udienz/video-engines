# Worker Gateway

- Status: Implemented in Milestone 5; artifact handoff changed in Milestone 6
- Code: [`services/worker-gateway`](../../services/worker-gateway/README.md), built on the fenced operations in [`ve_orchestrator.execution.attempts`](task-execution.md)
- Decisions: [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md), [MVP Worker Transport, Dispatch Queues, and Worker Credentials](../decisions/mvp-worker-transport-and-credentials.md), [MVP Worker Scheduling](../decisions/mvp-worker-scheduling.md)

The Worker Gateway is the only path by which a worker changes authoritative state. A worker holds one bearer token and the Gateway URL. It holds no PostgreSQL or Redis credential. A queue message wakes a worker up and grants nothing: the worker must claim the attempt here, and the Gateway accepts the claim only if the attempt is assigned to that worker.

## Authentication

Every request carries `Authorization: Bearer <token>`. The token is 32 random bytes; PostgreSQL stores its SHA-256 in `worker_credential`, never the token. Unknown or revoked tokens get `401 auth.unauthorized`, a disabled worker gets `403 auth.worker_disabled`. A token acts as one worker only.

`python -m ve_worker_gateway.enroll enroll` creates the node and worker rows if they are missing, issues a token, and writes it to a file with mode 0400. Repeating it keeps a token that is still valid, so it can run on every start. `--rotate` issues a new token and revokes the old ones; `revoke` revokes them all. Both print names only. See [Development environment](../development.md#workers).

## Protocol (version 1)

All paths are under `/v1`. Bodies are JSON, unknown fields are refused (`422 request.invalid`), and errors use the shared shape with a stable `code`.

| Call | Purpose |
|---|---|
| `POST /workers/register` | Go online with `max_concurrency`, runtime attributes, and capability reports |
| `POST /workers/heartbeat` | Worker-level liveness and telemetry; may carry a fresh capability report |
| `GET /assignments/next?wait=` | Long-poll for an attempt placed on this worker and not yet claimed; the body is a [dispatch message](dispatch-agent.md), `204` when none came in time. For a worker that cannot use the node's dispatch agent ([Remote Render Worker](remote-render-worker.md)). It grants nothing: the claim decides |
| `POST /attempts/{id}/claim` | Take an assigned attempt. Returns generation, timeout, lease, the task spec, and input artifacts. Repeating it returns the same claim |
| `POST /attempts/{id}/start` | Start executing; the timeout clock starts here |
| `POST /attempts/{id}/heartbeat` | Renew the lease. The reply says whether cancellation was requested and how long the worker has to stop |
| `POST /attempts/{id}/progress` | Report a phase and, only when trustworthy, a percentage. Does not renew the lease |
| `GET /attempts/{id}/inputs/{name}` | Stream a declared input to a worker without the store's disk. Needs the `X-VE-Generation` header; the reply carries `X-VE-SHA256` |
| `PUT /attempts/{id}/staged/{slot}` | Stream an output into the attempt's staging area. Needs `X-VE-Generation` and `X-VE-SHA256`; the slot appears only after the whole body arrived and matched. Repeating it replaces the slot |
| `POST /attempts/{id}/artifacts` | Promote an output the worker staged. Repeating the same handoff returns the same artifact |
| `POST /attempts/{id}/complete` | Report success with an artifact ID for every declared output |
| `POST /attempts/{id}/fail` | Report failure with a class (`transient`, `fatal`, `unknown`) and a reason code |
| `POST /attempts/{id}/cancelled` | Confirm that the worker stopped after a cancellation request |

Attempt calls after `claim` carry the `generation` the worker was given. A call is accepted only if the attempt is the task's current one, the generation matches, and the caller is the assigned worker. Anything else is `409 attempt.stale` or `409 attempt.not_assigned` and changes nothing, so a worker whose lease expired and whose task moved on cannot report progress, results, or artifacts. Duplicate `claim`, `complete`, `cancelled`, and artifact handoffs are harmless.

A worker that is not `ONLINE` (for example `DRAINING`) cannot claim: `409 worker.not_accepting`. Its dispatched attempt expires and reconciliation places it elsewhere.

## Footage calls

A worker with the validated capability `media.footage` downloads stock footage for requests the control plane has already searched, and holds no provider key. The calls are under `/v1/footage` and use the same bearer token. They are decided in [MVP Footage Worker on the Dell Node](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/mvp-footage-worker-on-dell.md).

| Call | Purpose |
|---|---|
| `GET /footage/next?wait=` | Claim the oldest searched request. Returns the generation, the download hosts per provider, and, per item, the media type, clip length range, size limit, and ranked hits with their download URLs. `204` when none came in time |
| `POST /footage/{request_id}/heartbeat` | Renew the lease |
| `PUT /footage/{request_id}/files/{item_id}/{hit_index}` | Send one downloaded file. The Gateway reads its type and length from the bytes and takes provenance from the saved hit |
| `POST /footage/{request_id}/items/{item_id}` | Say the worker is done with an item, with a failure code if it found nothing |
| `POST /footage/{request_id}/complete` | Close the request once every item is reported; answers with the request state |

Calls after the claim carry `X-VE-Generation`; a replaced or closed claim gets `409 footage.stale`.

## Capabilities

A report lists each capability with a status:

- `advertised`: the worker claims it but has not proven it. The scheduler ignores it.
- `validated`: the worker's own startup probe passed. Only these attract work.
- `failed`: the probe failed. The capability is revoked with `reason_code` (default `capability.probe_failed`).

Each report replaces the set: a capability that is missing from the latest report is revoked with `capability.not_reported`. Acceleration is a capability of its own (for example `ffmpeg.vaapi`), so a CPU fallback never passes as hardware.

## Artifact handoff

The worker copies the output to `staging/<attempt_id>/<slot>` in the store, then sends the slot name, artifact type, media type, size, SHA-256, and provenance. The Gateway verifies the staged bytes, publishes its own copy, and answers with the artifact ID and `PROMOTED`. The worker never chooses the object key and cannot declare an artifact durable. The steps and refusal codes are in [Artifact Storage](artifact-storage.md).

A worker without the store's disk stages through the Gateway instead: `PUT /attempts/{id}/staged/{slot}` writes `staging/<attempt_id>/<slot>` under a temporary name, checks size limit and hash while receiving, and renames only a complete, matching body (`413 artifact.too_large`, `422 artifact.integrity_mismatch`; nothing stays behind). The calls check the same ownership, state, and generation as every attempt call, and the slot must be an output the task declares; a download must be an input it declares (`404 input.not_found`). The handoff that follows is unchanged. Neither transfer call holds a database transaction while bytes move.

`complete` accepts only artifacts that this attempt handed off, each in its own slot. Claim returns predecessor outputs and pinned [instance inputs](workflow-instance-assets.md). For a `qc.report` output the Gateway reads the report from the store, and the result is accepted only with a valid [QC report](qc-and-approval.md#qc-results).

Milestone 6 removed `storage_provider`, `object_key`, and `durable` from the handoff body without a new protocol version: every worker lives in this repository and none was deployed. A body that still sends them gets `422 request.invalid`.

## Operations

- `/healthz`, `/readyz` (PostgreSQL, schema version, and the artifact store), and `/metrics`. The Gateway exposes the same `ve_stale_rejections_total` counter as the Orchestrator, labelled by operation.
- Every state change goes through the same transition function as the rest of the system, so it writes the audit event in the same transaction.
- The Gateway holds no state of its own, so any number of instances can run behind one address. Each runs the [storage recovery pass](artifact-storage.md#recovery).
