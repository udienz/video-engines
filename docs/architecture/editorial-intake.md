# Editorial Intake

- Status: Implemented in Milestone 6 (issue #71). This is the design note for that issue; we decided to ship it in the same pull request as the code.
- Code: [`ve_api.intake`](../../services/api/src/ve_api/intake.py), [`ve_api.routes`](../../services/api/src/ve_api/routes.py), contracts [`intake-request` v1 and v2 and `intake-result` v1](../../packages/contracts/README.md)
- Decision: [MVP Editorial Intake](../decisions/mvp-editorial-intake.md). Boundary: [Editorial Integration Boundary](editorial-integration-boundary.md)

A pipeline in `video-editorial` registers a package's assets and then submits the package. The engine checks the decision record and the assets, and starts one production for each accepted package revision. It never publishes.

## Choices in this design

The ownership split, automatic intake, and a service credential come from the decision record. The rows below are defaults we chose while building it; they are not confirmed yet.

| Question | Choice | Why |
|---|---|---|
| How the submitter authenticates | A bearer token per service, stored as SHA-256 | Same mechanism as workers; no dependency on the owner login (issue #44) |
| Synchronous or asynchronous | Synchronous, safe to repeat | One caller, no result queue to run; the caller retries until it has an answer |
| How an asset is referenced | `artifact:<artifact_id>@sha256:<hex>` in `artifact_ref` | The editorial schema allows only a string; this carries identity and content |
| Which workflow a package starts | One configured workflow for every package | No routing rule exists yet |
| How integrity is verified | Every referenced asset is read and hashed again at intake | The decision says the engine does not trust the editorial claim |

## Flow

1. For each asset: `PUT /api/v1/assets/{sha256}?artifact_type=media.video` with the file as the request body and its media type in `Content-Type`. The answer holds `artifact_ref`. A new asset answers 201, a known one 200.
2. `POST /api/v1/intake` with an `intake-request` v1 or v2 document. The answer is an `intake-result` v1 document.

The paths above go through the [ingress](ingress.md); the API itself serves them under `/v1`.

## Authentication

Every request carries `Authorization: Bearer <token>`. The token starts with `ves_`, is 32 random bytes, and only its SHA-256 is in `submitter_credential`. It grants asset registration and intake and nothing else. A worker token does not work here, and a submitter token does not work on the Worker Gateway.

```bash
python -m ve_api.submitters enroll --name video-editorial --token-file <path>
python -m ve_api.submitters enroll --name video-editorial --token-file <path> --rotate
python -m ve_api.submitters revoke --name video-editorial
```

`enroll` writes the token with mode `0400`, prints only names, and changes nothing when the file already holds a live token. In development, `make submitter` writes `secrets/ve_submitter_token`.

## The request

```json
{
  "schema_version": 1,
  "package": { "...": "an editorial production-handoff document" },
  "decision_record": {
    "decision_id": "DEC-1",
    "package_id": "PH-DEMO-001",
    "package_revision": "1.0",
    "contract_version": "0.2.1-draft",
    "policy_version": "balanced-0.1",
    "rubric_version": "r1",
    "outcome": "AUTO_ACCEPT",
    "decided_at": "2026-12-01T10:00:00Z",
    "decided_by": "policy-evaluator"
  },
  "correlation_id": "pipeline-run-42"
}
```

The sender for rendered packages uploads one `render.bundle` asset with role `render-bundle`; [`production-render`](../../config/workflows/production-render.json) reads it. Its format and limits are in [Render Bundle](render-bundle.md). A rendered package carries a second asset, `narration-script` (type `narration.script`), the text the voice reads; the engine speaks it once ([Narration Lifecycle](narration-lifecycle.md)). The package never carries production audio.

`package` must satisfy the editorial [`production-handoff` schema](../../packages/contracts/src/ve_contracts/schemas/external/video-editorial/production-handoff.schema.json), copied from `udienz/video-editorial` at commit `b8cce32`. That schema carries the optional `brand_id` and `target_platforms`, which the engine uses to check the destination ([qc-and-approval](qc-and-approval.md)), and the publishing metadata (`description`, `tags`, `language`, `audio_language`, `license`, `embeddable`, `public_stats_viewable`, `contains_synthetic_media`) and a `thumbnail` asset, which the publisher sends to the platform ([Publishing Adapters](publishing-adapters.md)). A contract test pins the copy's SHA-256. Fields the schema allows and the engine does not read are stored as received. The engine adds bounds: 200 assets, 128 characters for the package ID, and a request of at most `VE_INTAKE_MAX_BODY_BYTES` (1 MiB).

To accept a newer editorial schema, copy it again, change the pin in `ve_contracts.registry`, and update the model and fixtures. A change that existing requests would fail needs a new `intake-request` version.

## Videos: intake-request v2

A v2 package names the video it belongs to, following the video domain model we agreed on in `udienz/claude-project` (`docs/superpowers/specs/2026-12-09-video-domain-model-design.md`, issue #250). v1 packages keep working unchanged and create no video.

| Field | Rule |
|---|---|
| `id` | The `video_id`: `<family_slug>_<lang>_<format>_<edition>`, at most 64 characters, for example `fractal-pola-alam_id_short_std`. It is also the package ID |
| `family_id` | `fam_` and a 26-character ULID; opaque and never changed |
| `family_slug` | Lower-case words joined by `-`, at most 40 characters; unique across families |
| `topic_id` | Required (`TOP-…`) |
| `series_id`, `episode_number` | Optional, together |
| `language` | Required, BCP 47 (`id-ID`); its primary subtag is `lang` in the ID. `audio_language`, when present, has the same primary subtag |
| `format`, `edition` | `short` or `long`; edition `[a-z0-9]{1,8}`, usually `std` |
| `video_revision` | Content version, from 1 |
| `package_revision` | `<video_revision>.<n>`, for example `1.0`, `1.1`, `2.0` |

The [v2 JSON Schema](../../packages/contracts/src/ve_contracts/schemas/intake-request.v2.schema.json) checks each field; the model also checks the rules that tie fields together (the ID from slug, language, format, and edition; the revision prefix; the audio language). It does not use the pinned editorial schema yet: `video-editorial` adds its own v2 schema in a later step, and the pin follows.

In the acceptance transaction, intake creates the family and the video the first time it sees them and adds a `video_package` row ([Data Model](data-model.md#videos)). It refuses with 409:

- `intake.video_identity_mismatch` when a known family is sent with another slug, topic, series, or episode number, when the slug or the series episode belongs to another family, or when a known video is sent with another `language`;
- `intake.revision_regressed` when `video_revision` is lower than one already accepted for the video;
- `intake.video_final` when the video is already on its brand's YouTube channel ([Video Finality](video-finality.md)).

A refused package writes no family, video, or package row.

## Checks

| Code | Refused when |
|---|---|
| `intake.contract_invalid` | The body is not JSON that satisfies the contract |
| `intake.status_not_approved` | `package.status` is not `APPROVED_FOR_HANDOFF` |
| `intake.decision_not_eligible` | The outcome is `HOLD` or `REJECT` |
| `intake.override_incomplete` | `AUTHORIZED_OVERRIDE` without a rationale |
| `intake.decision_binding_mismatch` | The decision record and the package disagree on package ID, revision, outcome, decision ID, or policy version |
| `intake.decision_reused` | The decision already approved another package revision |
| `intake.asset_duplicate` | An asset ID appears twice |
| `intake.asset_missing` | A required asset has no `artifact_ref` |
| `intake.asset_ref_invalid` | The reference is not in the engine's format, for example a host path |
| `intake.asset_unregistered` | No promoted artifact has that ID |
| `intake.asset_identity_mismatch` | The artifact has another SHA-256 |
| `intake.asset_integrity_failed` | The stored bytes are missing or do not match the record |
| `intake.revision_conflict` | The revision was accepted with other content (other than its publication metadata, see below) |
| `intake.metadata_final` | Only the publication metadata changed, but the revision was already handed off to a destination |
| `intake.workflow_input_missing`, `intake.workflow_input_ambiguous`, `intake.workflow_input_invalid` | The assets cannot fill an [instance input](workflow-instance-assets.md) of the production workflow |

A broken reference on an optional asset does not refuse the package: it is left out with the warning `intake.optional_asset_omitted`. A new revision of an accepted package carries the warning `intake.earlier_revision_exists`, and `intake.render_input_unchanged` when its render inputs are those of an earlier revision of the same package ID ([render fingerprint](#render-fingerprint)).

## Latest active revision per Video

Accepting a package revision of a Video makes that revision the active one. Earlier productions of the same Video keep their state (`SUCCEEDED` stays `SUCCEEDED`), artifacts, audit events, and published versions, and are marked superseded: `workflow_instance.superseded_at` and `superseded_by_instance_id` (migration `0033`), with the audit event `workflow_instance.superseded`. An unfinished earlier production is cancelled through the normal owner-cancel path. Only the latest accepted revision of a Video is reviewable, approvable, and publishable; the owner views count each Video once.

The order is explicit: `video_package.video_revision`, then the numeric package sequence (`1.10` after `1.2`), then acceptance time and record ID. Videos are identified by `video_id` only: two Videos of one family, or two Videos with the same title, never supersede each other. A package without a Video (contract v1) is not superseded.

Reads derive the winner from this order as well, so a database that predates the marker already shows one production per Video; `scripts/reconcile_superseded_instances.py` writes the marker and cancels obsolete unfinished work, dry-run first (`--apply` to write), idempotent, and reports a conflict instead of guessing when the active revision cannot be determined.

An asset may state a `role` (an identifier such as `master`), which a workflow can select by. The `artifact_type` chosen at upload must match the declaration that reads the asset, for example `media.video`.

The engine does not run the editorial policy again. Scores, reviewer independence, and human review for religious content belong to `video-editorial`, which states the result in the decision record.

## Answers and retries

| HTTP | Body | What the submitter does |
|---|---|---|
| 201 | `intake-result`, `ACCEPTED` | Done |
| 200 | `ACCEPTED`, `replayed: true` | Done: this revision was already accepted |
| 422 | `REJECTED` with errors | Fix the package or its assets. The same revision may be sent again while it was never accepted |
| 200 | `ACCEPTED`, `replayed: false`, warning `intake.metadata_updated` | Done: only the publication metadata of an accepted revision changed, and it was updated without a new production |
| 409 | `REJECTED`, `intake.revision_conflict` | Create a new package revision |
| 409 | `REJECTED`, `intake.metadata_final` | The revision was already handed off; send a new revision, or edit the video on the platform |
| 409 | `REJECTED`, `intake.video_identity_mismatch`, `intake.revision_regressed`, or `intake.video_final` | Fix the video's identity or its revision; see [Videos](#videos-intake-request-v2) |
| 401, 413 | error body | Fix the credential or the request size |
| 503 | error body: `storage.unavailable` or `intake.not_configured` | Retry later. Nothing was decided |

A timeout or a network error is safe to retry. Intake is idempotent by package ID and revision: concurrent submissions of one revision create one production. Content means the `package` and `decision_record` objects in canonical JSON; `correlation_id` is not part of it.

## Status

`GET /v1/intake/{package_id}/{revision}` with the same token returns the status of a package that credential sent, as decided in [MVP Intake Status](../decisions/mvp-intake-status.md):

| Field | Meaning |
|---|---|
| `status` | `accepted`, `in_progress`, `awaiting_approval`, `hold`, `done`, `failed`, or `cancelled` |
| `stage` | `rendering` or `checking` while `in_progress`, else absent |
| `reason_code`, `message` | On `hold` and `failed`: a stable code and a fixed short text. No secrets, URLs with keys, or stack traces |
| `stages` | Four steps kept apart: `render` (`pending`, `running`, `done`, `failed`, `held`), `qc` (`pending`, `running`, `passed`, `failed`, `held`), `approval` (`pending`, `approved`, `auto_approved`, `rejected`), `publication` (`none`, `queued`, `uploading`, `retrying`, `published`, `failed`; an interrupted upload the owner has not resolved shows as `uploading`) |
| `output` | The video the render produced, as `artifact:<id>@sha256:<hash>`, once it exists. Never a path, a host, or a platform address |
| `workflow_instance_id`, `accepted_at`, `updated_at`, `completed_at` | Engine identifier and timestamps |

A package the credential did not send, and a package that does not exist, both return 404 `intake.not_found`: that is the only case where sending again is right. Poll; the engine does not call back. The owner API filters productions with `GET /v1/owner/instances?package_id=`.

`GET /v1/videos/{video_id}` returns a video sent with v2: its family (`family_id`, `family_slug`, `topic_id`, `series_id`, `episode_number`), `language`, `format`, `edition`, `finalized_at` and `final_package_revision` once the video is final, and `packages`, one entry per accepted package revision in the order they were accepted, each with `package_revision`, `video_revision`, `status`, `stages`, and `accepted_at` as above, plus `same_render_input_as` ([render fingerprint](#render-fingerprint)). Unlike the package status, any submitter credential may read it, so a sender can see a video's publications whatever token sent its earlier revisions; for that reason it leaves out the workflow instance, reason code, message, and output artifact, which only the sending credential reads. An unknown video returns 404 `video.not_found`. At most 100 packages are listed.

## What acceptance records

| Decision record and package | Engine record |
|---|---|
| `package.id`, `package.package_revision` | `intake_record.package_id`, `package_revision` (unique together) |
| `decision_id` | `intake_record.decision_id` (unique) |
| The whole decision record, including policy, rubric, and contract versions | `intake_record.decision_record` |
| The package document | `intake_record.package` |
| Both, hashed | `intake_record.content_sha256` |
| Verified assets | `intake_record.assets` and the workflow instance's `request` |
| The submitter | `intake_record.submitter_credential_id`, and the instance's `created_by` |

`intake_record` cannot be updated or deleted. The workflow instance is created in the same transaction, pinned to the active version of the workflow named by `VE_INTAKE_WORKFLOW_KEY`. While that variable is empty or names a workflow without a published version, intake answers 503.

## Changing the publication metadata of an accepted revision

Publication metadata does not change the video: `description`, `tags`, `license`, `embeddable`, `public_stats_viewable`, and `contains_synthetic_media` of the package. Sending an accepted revision again with only these fields changed does not start a new production. Until the revision is handed off to a destination, the engine records the new values as a row of `intake_metadata_update` (append-only, one row per change, audited as `intake.metadata_updated`) and answers `200` with the warning `intake.metadata_updated`. The record itself stays as it was received, because `intake_record` cannot change.

What publication reads, field by field: the owner's edit at handoff (`publication_plan.overrides`), then the newest value from `intake_metadata_update`, then the package as received, then the destination's default. A field the resubmission leaves out keeps its value, so metadata can be changed but not removed this way. Any other difference (title, assets, decision, language) is still `intake.revision_conflict`. Once a handoff to any destination exists, a metadata change is refused as `intake.metadata_final`; a repeat of what is already recorded stays a `200` replay. Changing the metadata of a video that is already published is a different path ([publication metadata](publishing-adapters.md)).

## Correlation and audit

The engine gives every request an `X-Request-ID` (or keeps the caller's) and records the optional `correlation_id`. Both are written with the audit events: `intake.accepted`, `intake.replayed`, `intake.rejected` (with the error codes), and `artifact.registered`.

## Not in this version

- Rights and provenance strings are stored, not validated.
- The engine has no rate limit on uploads or intake; a host that [opens intake](../decisions/mvp-public-intake.md) limits both in nginx.
- The sending side is tracked in [udienz/video-editorial#4](https://github.com/udienz/video-editorial/issues/4).
- Publishing needs the engine's own [approval gate](qc-and-approval.md).

## Render fingerprint

Since migration `0012` each accepted package records `intake_record.render_fingerprint` (`ve_api.render_fingerprint`): the SHA-256 of the canonical form of the workflow key, `language`, `audio_language`, and every verified asset as (role, content hash), without the thumbnail (the platform takes it after the upload). The asset ID, the title, description, tags, license, flags, taxonomy, and the revision numbers are not inputs, so a revision that only changes them has the same fingerprint as the one before. A package accepted before the column exists has none and is never matched.

When a revision has the fingerprint of an earlier revision of the same package ID, the answer carries the warning `intake.render_input_unchanged` naming the latest such revision. **That is all it does for now: the revision is still accepted as its own workflow instance and rendered again, while the earlier production is superseded by the [latest active revision rule](#latest-active-revision-per-video).** Reusing the earlier render and QC (DM8) is not built, because `intake_record` and `workflow_instance` are one to one and the publication, approval, status, and inventory reads find a package's metadata through the artifact, its instance, and that instance's intake record. A revision that shares an instance would need those joins and a mapping from revision to source instance, which is a decision record of its own (owner's choice 2026-12-09: record and show first).

`GET /v1/videos/{video_id}` lists `same_render_input_as` (the latest earlier revision with the same fingerprint) per package, but not the hash itself: any submitter reads that reply, and a plain hash of asset hashes would let one confirm a guess about another's assets. The hash is in the owner's inventory detail, where the dashboard shows it.

## Which workflow a package starts

Intake starts the workflow named by `intake.workflow_key`. A package with an asset whose role is `render-bundle` starts `intake.render_workflow_key` instead when it is set (dashboard setting or `VE_INTAKE_RENDER_WORKFLOW_KEY`); the render fingerprint uses the key that was started. With the second key unset, nothing changes: every package starts the first workflow, and a package whose assets the workflow cannot fill is refused with 422. This lets one engine take finished videos (`production-master`) and render bundles (`production-render`, where the engine renders and makes the voice) side by side.


## Changelog

- 2026-12-20: accepting a revision supersedes earlier productions of the same Video; the earlier `intake.earlier_revision_exists` warning now says the earlier revision was superseded instead of left as it is.
