# MVP Footage Worker on the Dell Node

- Status: Proposed (direction confirmed 2026-12-08; the three details under "Choices we decided" were left to us and are settled there)
- Decision date: 2026-12-08
- Scope: Where the footage loop runs, how it reaches PostgreSQL and the provider keys, and what the Worker Gateway gains to support it
- Amends: [MVP Footage Service](mvp-footage-service.md) (the "a process of its own" update of 2026-12-06 and the sentence that the loop runs in the control plane)
- Related: [Worker Gateway](../architecture/worker-gateway.md), [MVP Worker Transport, Dispatch Queues, and Worker Credentials](mvp-worker-transport-and-credentials.md), [MVP Secret Handling](mvp-secret-handling.md), [Footage Service Contract](../architecture/footage-service-contract.md)

## Context

The `footage` process runs on the development VM next to PostgreSQL. It needs four things: PostgreSQL, the credential key that opens the Pexels and Pixabay keys in the vault, outbound access to the providers, and a writable artifact store. The store is already S3 on the Dell 5070, reached over WireGuard.

We want the VM to hold the control plane only (API, Orchestrator, Gateway, Redis, PostgreSQL) and the Dell to hold everything that moves bytes. The render, media, and tts workers already run on the Dell with a Gateway token and nothing else: no database, Redis, or store credential (the Dell node compose file).

The footage process cannot move as it is. It would need a PostgreSQL connection and the vault key on the Dell, which breaks that rule. We rejected opening PostgreSQL on WireGuard for the same reason (see below).

## Decision

**Footage becomes a pull worker on the Dell node that talks only to the Worker Gateway.** It holds one bearer token, like the other workers, and nothing else.

### Split of work

| Stays on the VM (Gateway and Orchestrator side) | Moves to the Dell (worker side) |
|---|---|
| Request rows, lease, fencing, reaping of stuck requests | Provider search (`footage_providers.py`) |
| Opening the provider keys from the vault | Downloading the files, from provider hosts only |
| Checking the bytes of every candidate: type from the bytes, size limit, SHA-256 | Choosing renditions that fit the bundle limits |
| Storing candidates and provenance, the cache table, credit data | Interleaving results and the clip-fit check |
| Result status and per-item failure codes | Reporting hits and failures per item |

The existing rules in [MVP Footage Service](mvp-footage-service.md) do not change: photos and clips, three candidates per item, the 24-hour cache, rate limits, per-item failure codes, credits from provenance, and editorial judging.

### Gateway additions (protocol version 1, additive)

For a worker with the capability `media.footage`. Six calls:

| Call | Purpose |
|---|---|
| `GET /v1/footage/next?wait=` | Long-poll. Claims one pending request, sets a lease and a generation, and returns the request items and, only for the providers that request names, their keys. `204` when none came in time |
| `POST /v1/footage/{request_id}/heartbeat` | Renews the lease. Carries the generation |
| `POST /v1/footage/{request_id}/budget` | Asks for one call slot for a provider. `200` grants it, `429 footage.rate_limited` with a retry time refuses it |
| `PUT /v1/footage/{request_id}/files/{item_id}/{n}` | Streams one downloaded file. The Gateway checks type, size, and hash while receiving and stores it as a candidate; nothing stays behind on failure |
| `POST /v1/footage/{request_id}/items/{item_id}` | Reports the item: hit provenance (provider, source URL, author, license) per file, or a failure code |
| `POST /v1/footage/{request_id}/complete` | Closes the request. The Gateway computes `done`, `partial`, or `failed` from the item reports |

Every call after the claim carries the generation. A call from an expired lease or another worker gets `409 footage.stale`, as with attempts. A request whose lease expires goes back to `pending` and is reaped by the Gateway, as the loop does today.

### Rules we decided

- **The worker never sees the credential key or the vault.** The Gateway opens the keys and sends only those the request needs (a request for `pexels` only does not carry the Pixabay key). The keys travel over WireGuard in the claim response, are held in memory by the worker for that request, and are never written to disk, logs, errors, or audit events. A URL carrying a key (Pixabay) is redacted before it is logged, as today.
- **The worker is trusted for provenance, not for bytes.** The Gateway re-checks every file (type from the bytes, size, hash) before storing it. Provenance (author, license, source URL) comes from the worker; a compromised worker could misstate it, and that is the same trust we place in a worker that holds a provider key. The Gateway refuses a source URL whose host is not a provider host.
- **The worker has no store credential.** Files reach the store only through the Gateway, as the render and media workers already do.
- **One loop at a time.** The VM `footage` process keeps running until the Dell worker is validated. A setting (`VE_FOOTAGE_LOOP`, default on) turns it off; the lease already prevents both from taking the same request, but we switch one off to keep the audit trail clear.
- **Not a workflow task.** A footage request is not a task in a workflow, so the task and attempt machinery does not apply. It uses its own, smaller lease on the request row, which the loop already has. Mixing the two would add a task type nobody schedules.
- **Rate limits and the cache stay with the database.** The worker asks the Gateway for a slot before each provider call; the Gateway counts it against the Pexels and Pixabay limits, so no worker can bypass them.

### Evidence we will write down per step

Implemented, Tested (fake provider), Development validated (Dell worker and VM Gateway, a fake provider), Host validated (one real Pexels or Pixabay request through the Dell), Production accepted. The existing note that no live provider request has been made stays true until a real request runs.

## Alternatives we rejected

- **Open PostgreSQL on WireGuard and run the footage process on the Dell unchanged.** The Dell would hold `ve_database_url` and the vault key. A Dell compromise would expose the whole database and every stored credential. It is the cheapest change, and the node design says no.
- **Leave footage on the VM.** It uses about 85 MB and almost no CPU, so this is valid. We chose to move it so the VM holds the control plane only.
- **Give the Dell the vault key but not the database.** The Dell would open any credential, including publishing credentials, if it could reach the vault rows. The Gateway decrypting only what a request needs is narrower.
- **Make footage a workflow task.** It would put request rows and workflow tasks in two models for one concept.

## Consequences

- video-engines changes in three steps, one pull request each: (1) this record and the Gateway calls with tests against a fake worker; (2) the worker in `workers/media` (search, download, report) with a fake provider; (3) the `worker-footage` service in the Dell node compose file, the `VE_FOOTAGE_LOOP` switch, and the runbook.
- The Dell holds the provider keys in memory while a request runs. That widens what a Dell compromise exposes (Pexels and Pixabay keys) but not to the database, the vault, or other credentials. Rotating the two keys in the dashboard closes it.
- The Gateway gains one new route family and one lease. The OpenAPI snapshot and the Gateway tests change.
- Issue #192 (redeploying the footage process) is closed by the cutover, not before.

## Choices we decided

These three were open in the first draft. We decided them here, because each has a clear answer from the numbers and none needs the owner.

1. **Key delivery: once, in the claim response.** The worker is already trusted with the keys for the length of one request, so asking again per call adds a round trip and no protection. A request for one provider carries only that provider's key.
2. **Budget: asked before every provider call.** Pexels allows 200 calls an hour and Pixabay 100 a minute, and the terms are the risk: breaking them can cost the key. A request makes a handful of calls, so the extra round trip costs nothing, and the Gateway keeps one exact count.
3. **File size: 8 MiB for a photo, 40 MiB for a clip.** These are the limits the bundle reader already enforces ([Render Bundle](../architecture/render-bundle.md#limits-and-trust) and the credits rule in [MVP Footage Service](mvp-footage-service.md)), so a file the Gateway accepts is one the bundle can carry. A request is capped at 256 MiB in total, the same as the bundle read.
