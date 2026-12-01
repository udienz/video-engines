# MVP Dispatch Agent

- Status: Accepted
- Decision date: 2026-12-01
- Scope: How Dramatiq dispatch reaches workers without giving worker adapters broker or database credentials
- Clarifies: [MVP Job Queue](mvp-job-queue.md), [MVP Worker Runtime](mvp-worker-runtime.md) (rule 5), [MVP Worker Scheduling](mvp-worker-scheduling.md), `workers/README.md`

## Context

Several accepted documents state both that "workers are invoked through Dramatiq + Redis" and that "workers do not connect directly to PostgreSQL or Redis". A process that consumes Dramatiq messages is a broker client and must connect to Redis. Read literally, the two rules cannot both hold for the same process. The Milestone 0 assessment raised this as a gap; we decided on 2026-12-01 to resolve it with a per-node dispatch agent (option A).

## Decision

Each execution node runs one **dispatch agent**: a platform-owned process that is the only Dramatiq consumer on that node.

1. The dispatch agent holds the broker credential for that node. Worker adapters (Remotion, FFmpeg, TTS, QC, publishing) never receive a Redis URL or credential.
2. A Dramatiq message is a wake-up signal only. On receipt, the agent hands the task identifier and contract version to a local worker slot. The worker must still claim the task through the Worker Gateway with its own worker credential. The agent cannot claim tasks, renew leases, report progress, promote artifacts, or report results.
3. The agent holds no PostgreSQL credential and does not read task state from the database.
4. The agent acknowledges a message once it has been handed to a local worker or rejected (no free slot, unsupported contract version). A dropped or rejected message is safe: PostgreSQL reconciliation in the Orchestrator re-dispatches eligible work.
5. The agent is platform code, versioned and released with the control plane. It is not part of any replaceable worker adapter.
6. The agent runs in its own container. Worker adapters run in separate containers and receive only a Worker Gateway credential and their own configuration.
7. In the dispatch agent's Redis account, permissions are limited to what a consumer of the node's queues needs, where the Redis version supports access control lists.

"Workers do not connect directly to PostgreSQL or Redis" therefore applies to worker adapters. The dispatch agent is the single, explicit exception on the execution plane, and it has no authority over task state.

## Alternatives considered

- **Workers pull from the Worker Gateway (long-poll); Redis is used only inside the control plane.** Strongest isolation, but it would replace the accepted Dramatiq dispatch path to workers and needs its own decision.
- **Worker Gateway pushes work to workers over HTTP.** Every worker must run a reachable server. This adds network exposure and is harder to operate on a homelab LAN with containers.

## Resolved in Milestone 5

We settled the three open details, plus how workers authenticate, in [MVP Worker Transport, Dispatch Queues, and Worker Credentials](mvp-worker-transport-and-credentials.md): workers long-poll the agent over a node-local network, the agent only signals and never supervises, each node has its own queue and Redis account, and each worker has its own enrolled token.

## Consequences

- The "no direct Redis" guarantee holds for every worker adapter, which is the code most likely to change and the most exposed to untrusted media.
- One extra platform process per node, which must expose health and be covered by recovery tests (agent restart, duplicate delivery, message loss).
- The Worker Gateway remains the only path by which execution affects authoritative state.
