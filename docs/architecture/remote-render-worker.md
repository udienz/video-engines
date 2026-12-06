# Remote Render Worker

- Status: proposal by us (decision record [Remote Render Worker](../decisions/mvp-remote-render-worker.md)). Each section says whether it is implemented; the rest is design until its pull request merges. Nothing here has run on a dedicated host (acceptance levels below).
- Tracking: [#212](https://github.com/udienz/video-engines/issues/212)

## Current architecture (verified in code, 2026-12-06)

```
 control-plane host (one machine)
 +-------------------------------------------------------------------------+
 |  api   orchestrator   worker-gateway   dispatch-agent   redis   postgres |
 |                          |     ^             ^   |                      |
 |                          |     |             |   +-- Dramatiq queue     |
 |   artifact store  <------+     |  GET /v1/wake    ve.dispatch.<node>    |
 |   staging/ objects/            |                                         |
 |        ^   ^                   |                                         |
 +--------|---|-------------------|-----------------------------------------+
          |   | shared directory  | HTTP /v1 (claim, start, heartbeat, ...)
          |   +-------------------+-----------+
          |                                   |
        render worker (same host or same mounted store): reads inputs, stages outputs
```

What crosses hosts today: only the HTTP calls of the Worker Gateway protocol. What does not: artifact bytes (shared directory) and the wake-up (Redis through the agent). These two are the gaps.

## Proposed architecture

```
 control-plane host                                    render host (any network)
 +----------------------------------------------+      +--------------------------+
 | api  orchestrator  postgres  (redis, agent   |      |  render worker           |
 |                     only for local workers)  |      |   Remotion, FFmpeg, Piper|
 |  worker-gateway  <---- HTTPS, outbound only -------- |   scratch SSD (disposable)|
 |    GET  /v1/assignments/next   (pull)        |      +--------------------------+
 |    POST /v1/attempts/{id}/claim|start|...    |
 |    GET  /v1/attempts/{id}/inputs/{name}      |      Nothing listens on the render host.
 |    PUT  /v1/attempts/{id}/staged/{slot}      |
 |    POST /v1/attempts/{id}/artifacts (promote)|
 |  artifact store (durable) , Restic backup    |
 +----------------------------------------------+
```

Responsibilities stay where they are. The control plane creates and schedules jobs, registers workers and their capabilities, assigns attempts, keeps leases and retries, owns artifact metadata and promotion, derives intake status, runs QC, and holds the approval gate. The render host only claims, validates, fetches, renders, hashes, uploads, and reports. It has no database, Redis, or store credentials, and it never promotes anything itself.

## Job and worker contract

The contract for a render job is the existing set of records and documents. We checked each required field against the code and add nothing where it exists.

| Required field | Where it lives today | Gap |
|---|---|---|
| Worker identity | `worker` row (`id`, `node_id`, `name`), bearer token per worker (`worker_credential`, SHA-256) | none |
| Capabilities, render profiles | `worker_capability` (`advertised`, `validated`, `failed`, with details), `media.render` details list the enabled renderers | none |
| Worker version | `worker.runtime` (`adapter`, `adapter_version`, `voice`, hardware profile) reported at registration | The SDK version and the transport are added to `runtime` at registration (batch 3) |
| Job and correlation IDs | `task_instance.id`, `task_attempt.id`, `generation`, `workflow_instance.id`; request ID in logs | none |
| Input manifest | `ClaimResponse.inputs` (name, artifact ID, type, SHA-256, store, key, size) | none |
| Output manifest | `ArtifactHandoff` per slot, then `CompleteRequest.outputs` | none |
| State, progress | `task_instance.state`, `phase`, `progress_percent`, attempt state | none |
| Heartbeat, lease expiry | `task_attempt.last_heartbeat_at`, `lease_expires_at`; `worker.last_heartbeat_at` | none |
| Retry count, failure reason | `attempt_number`, `failure_class`, `failure_reason_code`, `failure_detail` | none |
| Timestamps | `claimed_at`, `started_at`, `deadline_at`, `finished_at`, `state_changed_at` | none |
| Lifecycle `queued → claimed → running → uploading → completed` | Task `READY → DISPATCHED → CLAIMED → RUNNING → SUCCEEDED`, plus `RETRY_WAIT`, `HOLD`, `FAILED`, `CANCELLED` | **Uploading is not a state.** The worker reports it as a progress phase (`uploading`); we do not add a state, so the state machine, its migration, and every consumer stay as they are |

Backward compatibility: wire documents keep `schema_version`. The new Gateway routes are additions to protocol version 1; no existing route, field, or state changes meaning. The pull response is the existing `dispatch-message` v1 contract, so there is no new document to version.

## Protocol additions (batch 2, implemented and tested on one machine)

| Route | Caller | Behavior |
|---|---|---|
| `GET /v1/assignments/next?wait=<s>` | worker | Returns the oldest `DISPATCHED` attempt placed on the calling worker whose lease has not expired, as a `dispatch-message` v1 body; `204` after `wait` seconds with none. Read-only: it grants nothing, the claim still decides. A worker that is not `ONLINE` gets `204`. |
| `GET /v1/attempts/{attempt}/inputs/{name}` | worker | Header `X-VE-Generation`. The attempt must belong to the caller, be `CLAIMED` or `RUNNING`, and carry that generation; the slot must be a declared input of the task. Streams the object with `X-VE-SHA256` and its length. A fenced worker gets `409 attempt.stale`. |
| `PUT /v1/attempts/{attempt}/staged/{slot}` | worker | Headers `X-VE-Generation`, `X-VE-SHA256`, `Content-Length`. Same ownership checks. Streams into `staging/<attempt>/<slot>` through a temporary name, verifies size and hash against the headers, then renames. Repeating it replaces the file atomically (idempotent). Over the size limit: `413 artifact.too_large`; hash mismatch: `422 artifact.integrity_mismatch`, nothing kept. |
| `POST /v1/attempts/{attempt}/artifacts` | worker | Unchanged. Verifies and promotes the staged file; repeating it returns the same artifact. |

Both streaming routes hold no database transaction while bytes move: the ownership check runs first in a short transaction, then streaming, then, for the PUT, nothing more to write (promotion is the handoff call). Storage failures map to the existing stable codes (`storage.unavailable` is retryable, `artifact.unsafe_object` is not).

The worker side adds `RemoteArtifactStore` (same `stage` and `fetch` as the filesystem store, bound to the attempt and generation at claim) and a pull loop in `Worker.run_forever` chosen by `VE_TRANSPORT` (`agent`, the default, or `gateway`). A remote worker needs `VE_GATEWAY_URL` and `VE_WORKER_TOKEN` only; the agent URL, node token, and storage directory are not required.

## Failure model

The existing recovery covers a remote worker unchanged; the table says which rule answers each case and which test proves it.

| Case | Rule | Test |
|---|---|---|
| Worker killed mid-render | Lease expires, reconcile marks the attempt expired, the task retries or holds | existing `test_dispatch_recovery.py`; `test_remote_worker.py` kills a real worker process with SIGKILL during a run, waits for the lease (`lease.expired`, attempt `FENCED`), and checks that a restarted worker finishes the task in a second attempt |
| Duplicate delivery | Claim is idempotent per attempt; the second claim is refused (`attempt.stale` or not assigned) | existing `test_worker_gateway.py`; `test_remote_transport.py` polls the assignment twice, claims it twice, and checks that one attempt exists and nothing new is placed |
| Stale worker finishes late | Generation fence rejects every call from the old generation, including the new PUT and GET | `test_remote_transport.py` |
| Upload interrupted | The temporary file is never renamed, the slot is absent, the handoff fails with `artifact.staged_missing`, the worker retries the whole upload | `test_remote_transport.py` (hash mismatch, oversize, nothing left), `test_artifact_store.py` (abort), `test_remote_worker_sdk.py` (retry from the start); `test_remote_worker.py` cuts a connection mid-body on a live server and checks that no slot and no temporary file remain and the task still finishes with one promoted artifact |
| Upload corrupt | Hash or size mismatch on PUT or on handoff; nothing promoted | `test_remote_transport.py` |
| Input missing or tampered | The worker verifies size and hash after every download and retries the whole file; after the retries the attempt fails as a transient storage failure | `test_remote_worker_sdk.py` |
| Invalid input manifest | The adapter rejects an invalid bundle before rendering (`render.bundle_invalid`, fatal) | existing `tests/unit/test_render_adapter.py`; wire-level variant added |
| Invalid render output | Today the worker only checks that `output.mp4` exists and is not empty (`render.output_invalid`, fatal); codec, size, and duration are checked later by the QC task. Batch 2 adds an `ffprobe` check in the worker before staging (one H.264 video stream, the size the scale asks for, positive duration), so a broken file is never uploaded. Duration is not compared with the narration: transitions may overlap scenes and we have not verified by how much | `test_render_output.py` (real ffprobe), `test_render_adapter.py` |
| Graceful shutdown | A stop signal ends polling at once; the running attempt gets `VE_SHUTDOWN_GRACE_SECONDS` to finish, then is cancelled and returned as transient `worker.shutdown` so the task is retried without waiting for its lease; scratch is cleaned either way. There is no deregistration call: the worker's heartbeat simply stops | `test_remote_worker.py`, `test_remote_worker_sdk.py` |
| Scratch cleanup | Attempt scratch is removed on every exit path | `test_remote_worker.py` (the scratch directory is empty after a chain), `test_remote_worker_sdk.py` |
| Capability mismatch | Placement refuses a worker without a validated capability; the task stays `READY` with `no_eligible_worker` | existing `tests/unit/test_scheduling.py`; `test_remote_transport.py` (a pull worker without the capability is offered nothing and the task keeps the reason) |
| Gateway or network down | Polling and heartbeats fail and are retried; a running attempt stops by itself at its deadline plus two heartbeat intervals (`task.timeout`); leases expire and the control plane reconciles | deadline: `test_remote_worker_sdk.py`; a live outage is not tested here: it is a host check (L3) in the [runbook](../runbooks/remote-render-worker.md#what-only-the-worker-host-can-prove-l3-and-the-owner-l4) |

## Resource-aware execution

The worker's `max_concurrency` stays 1 for render on the provisional host. Already present: the adapter refuses a bundle longer than `max_seconds` (`render.too_long`), a full scratch disk is classified transient (`storage.scratch_full`), a renderer killed by a signal such as the memory limit is transient (`render.killed`), clip preparation has FFmpeg timeouts, and the hardware profile reports free scratch (`scratch_mb_free`), CPU, and memory. Gaps that batch 2 closed: the renderer had no wall-clock limit of its own and stopped only on cancel or fence, so a worker cut off from the Gateway would have run past the task deadline (the run loop now stops it after the task's timeout plus two heartbeat intervals), nothing checked free scratch before inputs were fetched (the run loop now fails the task as `storage.scratch_full` first, using the claim's input sizes plus `VE_SCRATCH_HEADROOM_MB`), and a worker without a store directory reported `storage_ready: false`, which the scheduler treats as unfit for any task with inputs or outputs (the profiler now judges such a worker by its scratch disk). We add no second profiler.

## TTS on the remote worker

Evaluation, not a move. Piper runs inside the render process and needs the voice file (`id_ID-news_tts-medium`, tens of MB) in the render image, which the remote host pulls with the image like any other layer. Nothing about the transfer design depends on where narration runs. The benchmark times Piper alone (wall, CPU, peak RSS) so the [revisit triggers](../decisions/mvp-tts-in-render-worker.md#when-to-revisit) can be tested with data. No `media.tts` task type is added.

## Observability

Already present: worker state and last heartbeat (`worker`), telemetry (`worker.telemetry`), attempt phase and progress, failure class and code, retry count, and the orchestrator's Prometheus registry, which the Gateway also serves. Added in batch 3: queue wait, attempt duration, and heartbeat age as Prometheus series, transfer time, bytes, and failure codes at the Gateway ([Task Execution](task-execution.md#metrics)), and the SDK version and transport in `runtime`. Not added: owner-API fields for queue wait and a worker's last error. They would change the OpenAPI document and the dashboard client, and the Prometheus series answer the same questions for now; the owner view still shows state, last heartbeat, active attempts, capabilities, and resources. Logs stay structured and carry the attempt and request IDs; the worker never logs tokens or presigned content.

## Security

- The worker token is the only credential the render host holds. It is stored hashed on the control plane and is revocable (`worker_credential.revoked_at`).
- Transfer routes check ownership, state, generation, and that the requested slot belongs to the task, before any byte moves. A worker cannot read another task's inputs or write another attempt's staging.
- Object keys and slot names are validated against the same patterns the store uses; no path from the client reaches the filesystem.
- Staging is untrusted, as today: promotion re-reads and re-hashes the staged file and publishes a copy.
- TLS terminates at ingress. A worker on the public internet needs the ingress certificate to be publicly trusted or pinned; this is an owner decision recorded as open.
- Bandwidth abuse: size limits, one upload per slot, and the existing per-worker token give the control plane a place to throttle; no rate limiter is added yet.

## Ownership matrix

Checked 2026-12-06. No open pull request or branch of another implementer touches these files.

| Area | Files | Owner for this work | Active elsewhere |
|---|---|---|---|
| Gateway routes and schemas | `services/worker-gateway/src/ve_worker_gateway/{routes,attempts,schemas}.py` | this work, batch 2 | none |
| Worker SDK | `packages/worker-sdk/src/ve_worker/{runtime,client,config}.py`, new `remote_store.py` | this work, batch 2 | none |
| Artifact store protocol and filesystem adapter | `packages/artifact-storage/src/ve_artifacts/{store,filesystem}.py` | this work, batch 2 (one new method) | none |
| Dispatch | `services/orchestrator/src/ve_orchestrator/execution/{dispatch,settings}.py` | this work, batch 2 (pull nodes) | none |
| Render adapter | `workers/render/` | this work only where a gap is proven | [#175](https://github.com/udienz/video-engines/issues/175) HyperFrames merged; no open PR |
| Intake status | `services/api/src/ve_api/intake_status.py` | this work, batch 3 | [#75](https://github.com/udienz/video-editorial/pull/75) reads it from editorial; read-only |
| Runbooks and test matrix | `docs/runbooks/`, `docs/testing/test-matrix.md` | this work | PR [#210](https://github.com/udienz/video-engines/pull/210) edits `mvp-host-bringup.md` and `production-intake.md`; batch 4 waits for it to merge, no overlap in batches 1 to 3 |
| Editorial sender | `video-editorial/scripts/send_handoff.py` | not touched | [#70](https://github.com/udienz/video-editorial/pull/70) (draft) |
| Editorial research drafts | `video-editorial` research | not touched | [#59](https://github.com/udienz/video-editorial/pull/59) (draft) |
| Owner regression test | `tests/integration/test_owner_operations.py` | not touched | [#211](https://github.com/udienz/video-engines/pull/211) (draft) |

## Work split

1. **Batch 1** (this change): decision record, this document, links, and the issue. No code.
2. **Batch 2**: pull assignment, transfer routes, `RemoteArtifactStore`, worker transport switch, restart recovery, graceful shutdown, resource check, and their tests.
3. **Batch 3** (intake status stages and output, metrics, SDK runtime keys, editorial ledger): the submitter's status keeps render, QC, approval, and publication apart and carries the produced video as an artifact reference, without hostnames or paths.
4. **Batch 4**: the scenarios not yet covered (kill and lease recovery, duplicate delivery, cut upload, capability mismatch, scratch cleanup), `scripts/benchmark_render.py`, and the [runbook](../runbooks/remote-render-worker.md) with the host acceptance checklist.

## Acceptance levels

| Level | Meaning | State |
|---|---|---|
| L1 software complete | Code and tests merged, CI green | batches 1 to 3 merged; batch 4 in review |
| L2 development validated | Run on the development setup with a second process or host playing the render worker | partial: live tests on one machine with a real worker process; not on the development VPS, which we may not use |
| L3 host validated | Run on the dedicated worker host with measured benchmarks | needs the host |
| L4 production accepted | Owner approval after L3 | needs the owner |

A pull request here claims at most L1, and L2 only after its evidence is recorded in the test matrix. None claims L3 or L4.

## Benchmark plan

One script runs a representative bundle (the 110 s version 2 bundle and one short clip bundle) and records peak RSS and CPU time of the worker process tree, peak scratch use, wall time of each phase (fetch, FFmpeg preparation, narration, render, encode, upload), output size, and recovery time after the worker process is killed. Reports carry the host class (`local-dev`, `temporary-vps`, `dedicated-worker`) in their header, and a table row from one class is never shown as another. The script is `scripts/benchmark_render.py`; usage and the checklist for the real host are in the [runbook](../runbooks/remote-render-worker.md). Upload time comes from the Gateway metric, not from the script, and recovery time after a kill is asserted (under 15 s with the test's 3 s lease) but not recorded as a measurement. No real render has been benchmarked yet: it needs the Piper voice and a host that is not the development VPS. The provisional sizing (4 vCPU, 8 GB RAM, 100 GB scratch SSD, no GPU, Linux 64-bit) is a starting point for procurement, not a result.
