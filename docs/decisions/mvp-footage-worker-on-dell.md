# MVP Footage Worker on the Dell Node

- Status: Proposed (direction confirmed 2026-12-08; the design below was settled by us the same day)
- Decision date: 2026-12-08
- Scope: Where the footage loop runs, how it reaches PostgreSQL, and what the Worker Gateway gains to support it
- Amends: [MVP Footage Service](mvp-footage-service.md) (the "a process of its own" update of 2026-12-06 and the sentence that the loop runs in the control plane)
- Related: [Worker Gateway](../architecture/worker-gateway.md), [MVP Worker Transport, Dispatch Queues, and Worker Credentials](mvp-worker-transport-and-credentials.md), [MVP Secret Handling](mvp-secret-handling.md), [Footage Service Contract](../architecture/footage-service-contract.md)

## Context

The `footage` process runs on the development VM next to PostgreSQL. It does two kinds of work:

- **Search.** Small JSON calls to the Pexels and Pixabay APIs. They need the provider keys, the 24-hour cache, and the rate limits, all of which live in PostgreSQL and the vault.
- **Download.** Fetching the picture or clip a hit points to, checking it, and storing it. This moves the bytes and needs no key: the download URLs are public CDN links.

We want the VM to hold the control plane only (API, Orchestrator, Gateway, Redis, PostgreSQL) and the Dell to hold everything that moves bytes. The render, media, and tts workers already run on the Dell with a Gateway token and nothing else: no database, Redis, store, or vault credential (the Dell node compose file).

The footage process cannot move as it is, because it would need a PostgreSQL connection and the vault key on the Dell. We rejected opening PostgreSQL on WireGuard for the same reason (see below). The split above shows a better way: only the download has to move.

## Decision

**Search stays in the control plane. Download moves to a pull worker on the Dell that talks only to the Worker Gateway.** The worker holds one bearer token, like the other workers, and nothing else. The provider keys never leave the VM.

### The new flow

1. A request arrives and is `pending`, as today.
2. The control-plane loop takes it, searches (cache, rate limits, vault keys, license filter, interleaving, clip-length filter), and saves the ranked hits per item on the request row. The request becomes `searched`. A request with no hit for an item reports that item as failed right here, with the same stable code as today, and a request with no hit at all finishes without a worker.
3. The Dell worker claims a `searched` request through the Gateway, downloads the files each item's hits point to, inspects them, and streams them to the Gateway.
4. The Gateway re-checks every file, stores it as a candidate with provenance, computes the request result (`done`, `partial`, `failed`), and writes the audit event.

### Split of work

| Stays on the VM | Moves to the Dell |
|---|---|
| Request rows, lease, fencing, reaping | Downloading, from provider hosts only |
| Search: keys, cache, rate limits, license and clip-length filters | Reading the file's type, size, and (for a clip) length |
| Checking every received file again: type from the bytes, size limit, SHA-256 | Choosing the first rendition that fits the size limit |
| Storing candidates and provenance, credit data | Reporting each file or a failure per hit |
| Result status and per-item failure codes | |

The rules in [MVP Footage Service](mvp-footage-service.md) do not change: photos and clips, three candidates per item, the 24-hour cache, rate limits, per-item failure codes, credits from provenance, and editorial judging.

### Gateway additions (protocol version 1, additive)

For a worker with the capability `media.footage`:

| Call | Purpose |
|---|---|
| `GET /v1/footage/next?wait=` | Long-poll. Claims one `searched` request, sets a lease and a generation, and returns per item: media type, orientation, clip length range, and the ranked hits (provider, id, page URL, author, license, download URLs). `204` when none came in time |
| `POST /v1/footage/{request_id}/heartbeat` | Renews the lease. Carries the generation |
| `PUT /v1/footage/{request_id}/files/{item_id}/{hit_index}` | Sends one downloaded file, as the hit's position in the claim. The Gateway checks type, size, and (for a clip) length from the bytes, and keeps nothing on failure |
| `POST /v1/footage/{request_id}/items/{item_id}` | Reports the item as finished: which hits produced a file, and a failure code for the hits that did not |
| `POST /v1/footage/{request_id}/complete` | Closes the request. The Gateway computes the state from the item reports |

Every call needs a worker with the validated capability `media.footage` (`403 footage.not_capable` otherwise). Every call after the claim carries the generation in `X-VE-Generation`. A call from an expired lease or another worker gets `409 footage.stale`, as with attempts. A request whose lease expires goes back to `searched` and is reaped by the Gateway, as the loop does today.

### Rules we decided

- **No key reaches the Dell.** The worker has no vault, no key, no database, and no store credential. Search stays where the keys are. A Dell compromise exposes no provider key.
- **The worker is trusted for bytes only after the Gateway re-checks them.** The Gateway reads the type from the bytes, enforces the size limit, and computes the hash itself; it ignores any type or hash the worker states. Provenance (author, license, page URL) is taken from the saved hit, not from the worker, so the worker cannot misstate it.
- **Download hosts come from the control plane.** The claim names, per provider, the hosts a worker may download from. The worker refuses a URL that is not HTTPS or whose host is not on that list, follows no redirect, and stops at the size limit. The Gateway cannot see which URL a worker used, so it relies on its own byte checks, not on the worker's word.
- **Hits expire.** A download URL can stop working. A `searched` request older than one hour goes back to `pending` and is searched again, which the cache answers quickly.
- **File size: 8 MiB for a photo, 40 MiB for a clip,** the limits the bundle reader already enforces ([Render Bundle](../architecture/render-bundle.md#limits-and-trust) and the credits rule in [MVP Footage Service](mvp-footage-service.md)). A request is capped at 256 MiB in total, the same as the bundle read.
- **One mode at a time.** A setting (`VE_FOOTAGE_MODE`) is `local` (default; today's behavior, the process searches and downloads itself) or `remote` (the loop stops at `searched` and a Dell worker downloads). We switch it after the worker is validated. No request is lost by switching: the lease and the states are the same.
- **Not a workflow task.** A footage request is not a task in a workflow, so the task and attempt machinery does not apply. It uses its own, smaller lease on the request row, which the loop already has.

### Evidence we will write down per step

Implemented, Tested (fake provider and fake worker), Development validated (Dell worker and VM Gateway, a fake provider), Host validated (one real Pexels or Pixabay request through the Dell), Production accepted. The existing note that no live provider request has been made stays true until a real request runs.

## Implementation status (2026-12-08)

Steps 2 and 3 are built on this branch. Step 2: migration 0005 (saved hits, a claim generation, the states `searched` and `downloading`), the search phase (`VE_FOOTAGE_MODE=remote`), `ve_orchestrator.footage_remote`, and the Gateway calls above. Tested with a fake provider and a fake worker in `tests/integration/test_footage_worker.py`: the flow, the fencing of a worker that lost its claim, the byte checks, the item and size limits, and that no key reaches the worker. The worker (`workers/footage`, package `ve-worker-footage`) is built as step 3 and tested against this Gateway with a fake provider CDN. The Dell compose service, the cutover, and a real provider request are not built or run yet.

## Alternatives we rejected

- **Open PostgreSQL on WireGuard and run the footage process on the Dell unchanged.** The Dell would hold `ve_database_url` and the vault key. A Dell compromise would expose the whole database and every stored credential.
- **Send the provider keys to the Dell worker for each request** (the first version of this record). It works, but it puts two keys on the Dell for no gain: downloads need none.
- **Leave footage on the VM.** It uses about 85 MB and almost no CPU, so this is valid. We chose to move it so the VM holds the control plane only.
- **Make footage a workflow task.** It would put request rows and workflow tasks in two models for one concept.

## Consequences

- video-engines changes in steps on this one branch and pull request: (1) this record; (2) the `searched` state, saved hits, and the Gateway calls with tests against a fake worker; (3) the worker in `workers/media` (download, inspect, report); (4) the `worker-footage` service in the Dell node compose file, the `VE_FOOTAGE_MODE` switch, and the runbook.
- The request table gains the saved hits and a generation, and its state check gains `searched`. This is a migration, so the schema version and the OpenAPI snapshot change.
- The VM still calls the provider APIs, a few JSON calls per request, so its outbound access to them stays. Only the heavy downloads leave.
- Issue #192 (redeploying the footage process) is closed by the cutover, not before.
