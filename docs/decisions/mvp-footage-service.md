# MVP Footage Service

- Status: Accepted
- Decision date: 2026-12-06
- Scope: Who finds, downloads, and judges stock photos and video clips for a video, where the provider API keys live, and how the editorial scheduler learns whether the footage fits
- Issues: decision #183; photo service #184, video clips #185, and provenance-based credit block #191 are implemented in PRs #190, #200, and #197. The footage loop runs in its own `footage` process (PR #194) to preserve the orchestrator's read-only artifact mount. Live Pexels/Pixabay calls and VPS redeployment remain unverified (#185, #192).
- Amends: [Editorial Integration Boundary](../architecture/editorial-integration-boundary.md) and the sentence "Engines does not plan shots, search footage, or plan animation" in [Render Bundle](../architecture/render-bundle.md#compatibility)
- Related: [MVP Managed Configuration](mvp-managed-configuration.md), [MVP Secret Handling](mvp-secret-handling.md), [MVP Editorial Intake](mvp-editorial-intake.md)

## Implementation status (2026-12-06)

- Photo request/result API, provider adapters, credential vault integration, provenance storage, cache, rate limits, and fake-provider tests are merged in PR #190.
- Approval-page and YouTube-description credits are derived from stored provenance, not submitter text; merged in PR #197.
- Video clip search/download, MP4 inspection, and video credit form are merged in PR #200; bundle v3 consumer and Remotion playback are in PR #198. Editorial producer and three-frame clip judging are in video-editorial PRs #68 and #69.
- The footage loop moved to a dedicated `footage` process in PR #194. Issue #192 remains open until the new service is deployed on the VPS and the original real footage failure is reproduced successfully.
- Provider clients have only been tested with fake transports. No real Pexels/Pixabay request or target-host measurement is claimed.

## Context

`video-editorial` plans the visuals of a video (`visual-plan.v1`) and, today, also searches Pexels and Pixabay for the stock footage, reading `PEXELS_API_KEY` and `PIXABAY_API_KEY` from its environment. It then builds a bundle that already holds every picture, because the bundle gate refuses a shot without one.

We want fewer secrets in environments and all keys managed in the dashboard. We also want the editorial scheduler, which runs unattended, to learn whether the footage fits before anything is rendered.

An earlier version of this record (the same day) let the engine pick footage and render in one go, so the first person to see the pictures would have been the owner at approval, after render. We replaced it: the editorial side must judge the footage first.

## Decision

**The engine is a footage service. Editorial judges.** The flow:

1. The editorial scheduler sends a **footage request** to the engine: for each shot that needs stock footage, the media type, queries, license allowlist, orientation, and provider order.
2. The engine searches the providers with the keys from the dashboard vault, downloads the files, checks them, stores them as artifacts with provenance, and keeps up to a few candidates per shot.
3. The scheduler reads the result and judges it: license, size, aspect, reuse, and whether the picture fits the narration of its shot. No person is in this step: we want the pipeline to run unattended.
4. If a picture fits, editorial builds the bundle with the chosen pictures and sends the handoff as `production`, ready to render, exactly as today. If it does not fit, editorial sends a new request with different queries, at most twice per package. After that it uses the best candidate that passes the checks and scores above the threshold, or, when there is none, replaces the shot with a visual editorial makes itself (a text card or an SVG graphic). Nothing waits for a person.
5. The engine renders. The render path, the bundle, and the production workflow do not change.

Footage is judged **before** the editorial handoff decision (score, hard gates, `AUTO_ACCEPT`), because that decision is bound to the exact package revision. A picture chosen afterwards would be a new revision and would need a new evaluation.

**The provider keys live in the dashboard.** Two credentials join the service credentials in the vault: `footage.pexels_api_key` and `footage.pixabay_api_key`. They are write-only like the others. Editorial no longer needs either variable. A missing key fails the request with a clear code and is never skipped silently.

### Who owns what

| | Owner |
|---|---|
| Shot planning, shot kinds, durations, transitions | Editorial |
| Queries, license allowlist, ranking criteria, orientation | Editorial, in the request |
| Calling the provider, downloading, checking the file, storing it with provenance, the cache and rate limits | Engine |
| Judging whether a picture fits the narration or claim, whether a license is acceptable, and which candidate to use | Editorial |
| Data visuals and anything with a `claim_ref` | Editorial. Never requested from stock |
| Building the bundle and the handoff | Editorial |

This narrows the boundary written in #177 ("Engines does not plan shots, search footage"): the engine now searches, downloads, and stores, but it does not decide what the video shows.

[Editorial Intake](mvp-editorial-intake.md) says every required asset is registered before the handoff. That still holds: the footage is stored by the engine before editorial builds the bundle.

### Rules we decided

- **Two phases.** Phase 1 handles photos (#184, milestone M10), because the render bundle already renders stills. Phase 2 handles video clips (#185), after we decide how clips enter the bundle and Remotion can play them.
- **The request distinguishes `photo` and `video` from the start**, so phase 2 does not force a second contract change. In phase 1 a `video` item failed with `footage.video_unsupported`; phase 2 (#185) fetches clips, and the code stays in the schema for older readers.
- **A result is stored, not repeated.** Every candidate is stored as an artifact with provenance: provider, source URL, author, license, and `sha256`. Asking for the same request again returns the stored result and does not search again.
- **Failure is reported per item, not hidden.** No result, a missing key, a rate limit, or a provider error is returned with a stable code; the engine never substitutes another picture. Codes: `footage.credential_missing`, `footage.rate_limited`, `footage.no_result`, `footage.provider_error`, `footage.video_unsupported`.
- **Editorial does not retry until a result looks right.** A new request after a mismatch changes the queries and is limited to two per package. Judging is never repeated on the same candidates until a favorable result appears. After the limit, the best passing candidate is used, or the shot becomes a visual editorial makes itself. The replacement is explicit and recorded, never silent.
- **The judge is independent.** The reviewer that looks at the pictures runs in a context separate from the one that wrote the queries, like the other reviewers in the [boundary](../architecture/editorial-integration-boundary.md#automated-editorial-handoff). It gives a score and a reason.
- **Every decision is recorded for later audit**: the candidates it saw, scores, reasons, the round, and the final choice. The owner can check them afterwards; it is not a gate.
- **The editorial rule for substantive religious content stays**: a person reviews before the handoff. Footage is part of the revision, so such a package still needs that review, whatever this record decides about footage.
- **No report-only phase: the scheduler is unattended from the start** (we decided 2026-12-06, after weighing the risk). A wrong score threshold is not caught by a person. The risk we accept: an early mistake in the judge can put a poor picture into a video that is rendered and uploaded as private. The public-upload approval gate and the audit records limit the damage. The threshold starts as a conservative default and is tuned from the audit records.
- **Credits are shown and published.** Credits are built from the provenance of the pictures in the bundle. The approval page lists provider, author, and license of every picture, and the same credits go into the YouTube description.
- **How credits find the pictures (2026-12-06, #191; we decided).** The bundle and the package do not change. The engine opens the `render-bundle` asset of the package, hashes every picture in it, and looks the hashes up in `footage_candidate`, which the engine wrote itself when it downloaded them, for requests of the same submitter. Editorial sends no credit text and no list of hashes, so there is nothing to trust. A picture the engine did not fetch for that submitter (a graphic, a Wikimedia picture, another submitter's file) has no credit here. A package on the master MP4 route has no bundle and no credit block. The bundle is read at most 500 files, 40 MiB each (a clip), 256 MiB in all; a bundle over that or unreadable gives `credits.bundle_unreadable` or `credits.bundle_too_large`.
- **3D models under CC BY (2026-12-26).** The same credit block also names every CC BY model in the bundle, matched by hash against the visual asset registry's source record, whoever submitted the bundle. Model lines come first, so they are the last to be dropped.
- **What the description does when the credits do not fit.** The YouTube description is the owner's text, a blank line, then `Footage credits`, a line naming the providers with their links, and one line per picture (`Photo by <author> on <Provider> (<license>): <link>`). The limit is 5000 bytes. The owner's text is never cut. When the per-picture lines do not fit they are dropped from the end and one line says how many; the heading and the provider links always stay, because Pexels and Pixabay require them. When even that does not fit, the upload fails with `publish.credits_too_long` and the owner shortens the description. Other platforms get no credit block yet. The approval page lists every picture; it shows the code when the bundle cannot be read.
- **Keys stay out of everything.** Never in logs, errors, audit events, artifacts, or responses. Pixabay takes its key in the URL, so a URL is redacted before it is logged or stored.

### Limits that come from the bundle and the providers

- The bundle accepts files of at most 8 MiB, `.png` or `.jpg`, and at most 200 distinct images ([Render Bundle](../architecture/render-bundle.md#limits-and-trust)). The engine downloads a rendition that fits, not the original, and refuses a file above the limit.
- Downloads are made only from the provider hosts, over HTTPS, without following a redirect to another host. The file type is checked from its bytes, not from the name or header. The render worker keeps no network access.
- The provider terms were read on 2026-12-06. Pexels: 200 requests per hour and 20,000 per month, a visible link to Pexels and photographer credit, no bulk use, and new API key issuance is paused at the moment. Pixabay: 100 requests per 60 seconds, responses cached for 24 hours, images downloaded to our server and not hotlinked. Neither page forbids or explicitly allows use by one owner on their own server; giving another party access with our key is forbidden. The 24-hour cache and the rate limits are built into the service, and a request asks for few candidates so it does not look like bulk use.

## Alternatives we rejected

- **The engine picks and renders in one go** (this record's first version). The owner would first see the pictures after render, and a bad picture costs a render. Judging also belongs to editorial.
- **A relay route with editorial doing the search and download.** Editorial would still need the keys' network access, and nothing would be stored on our side before the handoff.
- **The render worker resolving footage inline.** The worker would need network access and the keys, which breaks the rule that a worker never sees a credential and that the bundle is data with no network route.
- **Keeping the keys in editorial's environment.** Against our wish to manage secrets in the dashboard.

## Choices we confirmed (2026-12-06)

These are settled. Details that depend on the code are fixed when #184 and the editorial work are built. From the earlier version, we kept: the step runs in the control plane, the PostgreSQL cache, provider order from the request, reuse limit of 2, and credits in the YouTube description. We dropped the unresolved bundle version and the `resolve` object, because the bundle now always arrives with its pictures.

| Choice | Default |
|---|---|
| Where the engine runs now | On a VPS, next to or reachable from the scheduler, until the Dell 5070 is set up. The editorial client uses `VE_INTAKE_URL`, so nothing changes when the engine moves; public forwarding rules are needed only then |
| Where the service runs | In the control plane, in a process of its own (`footage`, updated 2026-12-06 below). A request is a database row that a loop works through |
| The request and the result | `POST /v1/footage/requests` creates a request, `GET /v1/footage/requests/{id}` returns its status (`pending`, `running`, `done`, `partial`, `failed`) and per item the candidates (`sha256`, provenance, size, dimensions) or a failure code. Submitter token auth; a submitter sees only its own requests. Same request, same result |
| How editorial gets the bytes | A route to download a stored candidate by `sha256`, for the submitter that asked. Editorial puts the chosen files into the bundle and uploads it as today, so the bundle format does not change. Referring to stored assets by `sha256` inside the bundle (no second transfer) is a later change if the volume asks for it |
| Candidates per item | 3 |
| Review rounds | 2 new requests per package, then the best passing candidate above the score threshold, or a visual editorial makes itself. The package is never held for a person because of footage |
| How editorial judges | Deterministic checks first (license, size, aspect, reuse, provenance), then an independent reviewer that looks at the picture against the narration of the shot and gives a score and a reason. No person in the loop; decisions are recorded for audit; the threshold starts conservative and is tuned from those records. Owned by `video-editorial` |
| Reuse limit | One asset in at most 2 shots, enforced by editorial |
| Where the cache lives | A PostgreSQL table with an expiry time |
| Who is told of a failure | The scheduler reports failures to the owner. The engine itself notifies only for `footage.credential_missing`, since only the owner can fix it |
| Reaching the route from outside | Through the existing public-intake forwarding rules and rate limits ([Intake Reachable from Outside](mvp-public-intake.md)) |

## Consequences

- video-engines changes: two credentials in the dashboard, a footage request and result API, a loop that works through requests, tables for requests, candidates, and the cache, error codes, and the credit block in the published description. The render worker, the bundle, and the production workflow do not change.
- video-editorial changes: the scheduler sends requests, reads results, judges them, and builds the bundle with the chosen files; the Pexels and Pixabay key variables go away; the providers that need no key (Openverse, Wikimedia Commons, NASA) stay in editorial.
- The published description gains a credit block, so the publish metadata code ([`publish_metadata`](../../services/orchestrator/src/ve_orchestrator/publish_metadata.py)) and its length limits change too.
- Pexels is not usable until it issues a key again; Pixabay can be tested first.
- The engine host needs outbound access to the provider hosts. This is checked on the target node when #184 is built.
- Phase 2: how clips travel is settled by default in [Render Bundle version 3](../architecture/render-bundle.md#version-3-stock-video-clips) (clips as `.mp4` files in the bundle, prepared by the worker, no audio). The footage service fetches clips from Pexels and Pixabay (#185, [contract](../architecture/footage-service-contract.md)) and credits them as "Video by". Not yet run against the real providers.

## Update, 2026-12-06: a process of its own

The first real run showed that the loop could not run inside the orchestrator: the orchestrator mounts the artifact store read-only, on purpose, and CI checks that. The loop stores the candidates it downloads. We chose a separate `footage` process (the same package, `python -m ve_orchestrator.footage_service`) with a writable store, the credential key, and outbound access to the providers, over loosening the orchestrator, which holds the platform credentials. The decision above is unchanged; only where the loop runs changed. Issue #192.
