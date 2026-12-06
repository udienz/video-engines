# Remote Render Worker: Pull Assignment and HTTP Artifact Transfer

- Status: proposal by us for review; no host exists yet, so nothing here is validated on one (issue [#212](https://github.com/udienz/video-engines/issues/212))
- Date: 2026-12-06
- Scope: how a render worker runs on a machine that is not the control-plane host, without a second queue and without changing the claim, lease, and fencing protocol

Design detail, protocol tables, tests, and the work split are in [Remote Render Worker](../architecture/remote-render-worker.md).

## Problem

The development VPS has 2 vCPU, 3.9 GB RAM (about 1.5 GB available), 2 GB swap that is nearly full, and one 40 GB disk with about 4.6 GB free (measured 2026-12-06). One render peaked at 1.5 GiB in a cgroup on a development host, and Remotion with Chromium and FFmpeg does not fit beside PostgreSQL, authentik, and the engine services. Rendering must move to a dedicated host.

The code audit found that almost everything a remote worker needs exists, and two things do not:

1. **Artifact bytes travel through a shared directory.** `Worker` reads inputs and stages outputs through `ArtifactStore`, and its only implementation mounts the store directory on the worker.
2. **A worker learns about work from the per-node dispatch agent**, which consumes a Redis queue. A remote worker must not reach Redis, and publishing the agent is an extra inbound surface.

## Decision

1. **Keep the protocol, add two transports.** Claim, start, heartbeat, progress, handoff, complete, fail, cancelled, the generation fence, leases, retries, and reconciliation stay as they are. A remote worker uses only HTTPS calls to the Worker Gateway, always outbound.
2. **Pull assignment through the Gateway.** `GET /v1/assignments/next` long-polls PostgreSQL for an attempt that the Orchestrator already placed on this worker (`DISPATCHED`, lease not expired) and returns the same body as the dispatch message. No Redis, no agent, no new queue. Nodes listed in `VE_EXEC_PULL_NODES` get no outbox row, so Redis does not collect messages nobody consumes. The agent path stays the default and is unchanged.
3. **Artifact bytes through the Gateway.** Two streamed endpoints, both bound to one attempt and its generation: `GET /v1/attempts/{attempt}/inputs/{name}` and `PUT /v1/attempts/{attempt}/staged/{slot}`. The Gateway keeps owning promotion: after the PUT, the existing `POST .../artifacts` handoff verifies size and SHA-256 and promotes, exactly as today. The worker SDK gets a `RemoteArtifactStore` with the same `stage` and `fetch` interface, so adapters and `TaskContext` do not change.
4. **No new database tables, no migration in the first release.** The pull query reads `task_attempt`, which already has an index on `(worker_id, state)`. The pull node list is configuration.
5. **TTS stays in the render task.** This is the existing default ([TTS record](mvp-tts-in-render-worker.md)). Moving a render off the VPS moves Piper with it; the record's revisit triggers still apply and the benchmark (below) times Piper separately on whatever host runs it.
6. **The worker's disk is scratch only.** The only durable copy of an output is the one the Gateway promoted into the artifact store. A worker that loses its disk loses nothing but the attempt in flight, which the lease then recovers.

## Options

| | A. Gateway pull and HTTP transfer (chosen) | B. Mount the store on the worker (NFS or SSHFS) | C. Remote Redis plus object store | D. Separate job queue service |
|---|---|---|---|---|
| New inbound surface | None: worker connects out to the Gateway that already exists | A network filesystem port between hosts | Redis and S3 endpoints exposed | A new service |
| Fits the "workers never touch Redis or storage directly" rule | Yes | No: the worker writes the store directly | No | Yes, but duplicates what PostgreSQL does |
| New code | Two Gateway endpoints, one pull route, one SDK store | Mount configuration only | An S3 adapter plus Redis exposure | A queue |
| Fencing of writes | Per attempt and generation | None: a fenced worker could still write | Per object, not per attempt | New |
| Works over a WAN or VPN | Yes (HTTPS, whole-file retry) | Poorly | Yes | Yes |
| Cost | Control-plane host carries the transfer bytes | None | New service | New service |

B is the shortest path and is still valid on one LAN, but it hands a remote host write access to the store and cannot fence a stale worker. C and D add components that the audit did not need. The chosen design costs one thing the others avoid: every byte crosses the Gateway. For the target workload (a few hundred MB per render at most) that is acceptable; a measured need would justify the object-store adapter that [the storage record](mvp-storage-evolution-and-retention.md) already plans.

## Consequences

- The default deployment is unchanged. A worker without `VE_TRANSPORT=gateway` behaves exactly as before, and the dispatch agent, Redis, and the filesystem store keep working.
- The Gateway gains two long-lived streaming routes. Their size limit is `VE_STORAGE_MAX_ARTIFACT_BYTES`, their time limit is the worker's handoff timeout, and they hold no database transaction while streaming.
- A pull poll costs one indexed query per worker every `VE_EXEC_ASSIGNMENT_POLL_SECONDS` (default 2) while the poll is open. With a handful of workers this is negligible; a larger cluster would justify `LISTEN`/`NOTIFY`, which we do not build now.
- Bandwidth and latency between the worker and the control plane become part of render time. The benchmark records upload and download duration on their own.
- A worker still needs its token over a protected channel. The Gateway is already behind [ingress](../architecture/ingress.md) with TLS; a remote worker must trust that certificate chain or the public one.

## What this does not solve

- **The control-plane host is still short on disk.** Transfer through the Gateway writes staging and objects on the control plane's disk. The dedicated artifact disk from the [storage record](mvp-storage-evolution-and-retention.md) is still required before real production.
- **The `worker-gateway` readiness failure** is a separate finding ([#213](https://github.com/udienz/video-engines/issues/213)): the image is older than the schema.
- **Transfer integrity is whole-file.** An interrupted download or upload is retried from the start; there is no byte-range resume. We chose this for simplicity; a render input or output of a few hundred MB makes it cheap enough. Revisit with measurements.

## Not decided

- The worker host, its network path to the Gateway (public HTTPS, VPN, or tunnel), and the credential delivery to it. Owner decision; the runbook lists what the host must provide.
- Whether a second worker image is needed for HyperFrames. Unchanged from [#175](https://github.com/udienz/video-engines/issues/175).
