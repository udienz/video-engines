# MVP Footage Resolution

- Status: Accepted
- Decision date: 2026-12-06
- Scope: Who finds, picks, and downloads stock photos and video clips for a production handoff, and where the provider API keys live
- Issues: decided in #183; implemented in #184 (photos) and #185 (video clips)
- Amends: [Editorial Integration Boundary](../architecture/editorial-integration-boundary.md) and the sentence "Engines does not plan shots, search footage, or plan animation" in [Render Bundle](../architecture/render-bundle.md#compatibility)
- Related: [MVP Managed Configuration](mvp-managed-configuration.md), [MVP Secret Handling](mvp-secret-handling.md), [MVP Editorial Intake](mvp-editorial-intake.md)

## Context

`video-editorial` plans the visuals of a video (`visual-plan.v1`) and, today, also searches Pexels and Pixabay for the stock footage, reading `PEXELS_API_KEY` and `PIXABAY_API_KEY` from its environment. It then builds a bundle that already holds every picture, because the bundle gate refuses a shot without one.

We want fewer secrets in environments and all keys managed in the dashboard. We also want a handoff to be ready for production even when the stock footage is not chosen yet.

We first looked at a relay: the engine would expose a search route and editorial would call it with its submitter token. We dropped that, because the engine downloads the files anyway (Pixabay requires it), and a public route would only add surface.

## Decision

**The engine resolves the footage.** A handoff keeps the status `production` and is ready to render. A shot whose picture is not chosen yet is marked unresolved and carries rules. A `resolve footage` step runs before `render`: it searches the providers, picks results by the rules, downloads the files, and produces a bundle in which every shot has its picture. Then `render` runs as it does today.

**The provider keys live in the dashboard.** Two credentials join the service credentials in the vault: `footage.pexels_api_key` and `footage.pixabay_api_key`. They are write-only like the others. Editorial no longer needs either variable. A key that is missing makes the step fail with a clear code, not a silent skip.

### What editorial keeps and what the engine takes

| | Owner |
|---|---|
| Shot planning, shot kinds, durations, transitions | Editorial |
| Queries, license allowlist, ranking criteria, orientation | Editorial, in the handoff |
| Data visuals and anything with a `claim_ref` | Editorial. A shot with `claim_ref` `UNASSIGNED` is never resolved from stock |
| A shot editorial already resolved | Editorial. The engine leaves it untouched, so manual and agent-made choices still work |
| Calling the provider, applying the rules, downloading, checking the file | Engine |
| Judging whether a license is acceptable | Editorial. The engine only checks the license named by the provider against the allowlist it received |

This narrows the boundary written in #177 ("Engines does not plan shots, search footage"). The engine now searches and picks, but only by rules it is given, and it does not decide what the video shows.

One more consequence for [Editorial Intake](mvp-editorial-intake.md): "every required asset must already be registered in Artifact Storage" holds for assets editorial supplies. The engine registers the footage it resolves itself, as artifacts, before render.

### Rules we decided

- **Two phases.** Phase 1 resolves photos (#184, milestone M10), because the render bundle already renders stills. Phase 2 resolves video clips (#185), after we decide how clips enter the bundle and Remotion can play them.
- **The shot contract distinguishes `photo` and `video` from the start**, so phase 2 does not force a second contract change. In phase 1 an unresolved `video` shot is refused with `footage.video_unsupported` and the workflow goes on HOLD.
- **A choice is stored, not repeated.** Every resolved asset is stored as an artifact with provenance: provider, source URL, author, license, and `sha256`. A re-render uses the stored assets and does not search again, so search results changing over time cannot change a video.
- **Failure means HOLD.** No result, a missing key, a rate limit, or a provider error puts the workflow on HOLD with a notification (see [HOLD notifications](mvp-hold-notifications.md)). The engine never substitutes another image silently. Codes: `footage.credential_missing`, `footage.rate_limited`, `footage.no_result`, `footage.provider_error`, `footage.video_unsupported`.
- **Credits are shown at approval and published.** The owner first sees the images at QC and approval, after render, so the approval page lists provider, author, and license of every resolved asset. The same credits go into the YouTube description.
- **Keys stay out of everything.** Never in logs, errors, audit events, artifacts, or responses. Pixabay takes its key in the URL, so a URL is redacted before it is logged or stored.

### Limits that come from the bundle and the providers

- The bundle accepts files of at most 8 MiB, `.png` or `.jpg`, and at most 200 distinct images ([Render Bundle](../architecture/render-bundle.md#limits-and-trust)). The step downloads a rendition that fits, not the original, and refuses a file above the limit.
- Downloads are made only from the provider hosts, over HTTPS, without following a redirect to another host. The file type is checked from its bytes, not from the name or header. The bundle trust rules do not change, because the render worker stays without network access.
- The provider terms were read on 2026-12-06. Pexels: 200 requests per hour and 20,000 per month, a visible link to Pexels and photographer credit, no bulk use, and new API key issuance is paused at the moment. Pixabay: 100 requests per 60 seconds, responses cached for 24 hours, images downloaded to our server and not hotlinked. Neither page forbids or explicitly allows use by one owner on their own server; giving another party access with our key is forbidden. The 24-hour cache and the rate limits are built into the step.

## Alternatives we rejected

- **A relay route in the engine, with editorial doing the search.** Editorial would still choose and download, so the handoff could not be ready before footage is chosen, and a new route needs auth, rate limits, and an nginx rule.
- **Keeping the keys in editorial's environment.** Against our wish to manage secrets in the dashboard.
- **The render worker resolving inline.** The worker would need network access and the keys, which breaks the rule that a worker never sees a credential and that the bundle is data with no network route.

## Choices we confirmed (2026-12-06)

These are settled. Details that depend on the code are fixed when #184 is built.

| Choice | Decision |
|---|---|
| Where the step runs | In the control plane, like [publishing](../../services/orchestrator/src/ve_orchestrator/publishing.py), which already holds the only copy of a platform credential outside the vault. The step is placed between intake and `render` |
| How an unresolved bundle is carried | An unresolved bundle is its own `schema_version` that only the resolver reads; its output is a normal version 2 bundle, registered as a new artifact. A render worker that receives an unresolved bundle refuses it as `render.bundle_invalid`, so a skipped step fails fast |
| How a shot declares its rules | A `resolve` object in place of `image`, with exactly one of the two present: media type, queries, license allowlist, ranking criteria, orientation |
| Where the 24-hour cache lives | A PostgreSQL table with an expiry time |
| Provider order and ties | The handoff names the order; a tie goes to the first result in provider order, so the choice is repeatable |
| Reuse limit | One asset in at most 2 shots, the same limit editorial applies |
| Credits | Listed on the approval page and written into the YouTube description. The engine builds the credit block from the stored provenance and adds it to the description it publishes; wording follows each provider's attribution terms (a visible link to Pexels and the photographer for Pexels, the source for Pixabay) |

## Consequences

- video-engines changes: credentials in the dashboard, a new step and artifact types, a bundle contract extension, error codes, and the approval page. The render worker does not change.
- video-editorial changes (#60): it writes unresolved shots and their rules, the bundle gate allows them, and the Pexels and Pixabay key variables go away. The providers that need no key (Openverse, Wikimedia Commons, NASA) stay in editorial.
- The published description gains a credit block, so the publish metadata code ([`publish_metadata`](../../services/orchestrator/src/ve_orchestrator/publish_metadata.py)) and its length limits change too.
- Pexels is not usable until it issues a key again; Pixabay can be tested first.
- The engine host needs outbound access to the provider hosts. This is checked on the target node when #184 is built.
- Phase 2 needs its own decision on how clips travel ([Render Bundle](../architecture/render-bundle.md#not-in-this-version-clips-and-animation)).
