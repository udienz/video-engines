# Inventory

- Status: Implemented and tested (by Video: Implemented, Tested). Not validated on a host; no credential is enrolled and no producer sends yet.
- Code: [`ve_api.inventory`](../../services/api/src/ve_api/inventory.py) (producer route), [`ve_api.inventory_register`](../../services/api/src/ve_api/inventory_register.py), [`ve_api.inventory_query`](../../services/api/src/ve_api/inventory_query.py), [`ve_api.inventory_owner`](../../services/api/src/ve_api/inventory_owner.py), [`ve_api.inventory_producers`](../../services/api/src/ve_api/inventory_producers.py)
- Tables: [Data Model](data-model.md#inventory)

The inventory lists every Video known to the engine and what happened to it, from authoring or handoff through production and publication. Studio-owned Videos use the Studio catalog and queue; Git-owned Videos can arrive from Video Editorial or another registered producer. The inventory records source and ownership without making one editorial repository a prerequisite.

```
Studio catalog or Git producer -> POST /v1/inventory / Studio API -> PostgreSQL -> dashboard
```

The producer registry supports `video_editorial`, `git_repository`, and `studio`; `studio` is used for Videos with `owner = studio` and shares write authority for titles and editorial status with `video_editorial` (see [Studio](studio.md)). `video_editorial` remains specific to the Git-owned catalog. The engine records producer identity and enforces field-level authority. AI agents have no credential and no path to the route. The inventory is read-only in the dashboard.

## Who writes what

One row per `(package_id, package_revision)`, compared as exact text (`1.1` and `1.10` are two items). Each field has one authority; Studio and Video Editorial both hold editorial-field authority for their own Videos, while `git_repository` owns repository metadata.

| Producer | May write | Event kinds |
|---|---|---|
| `video_editorial` | `title`, editorial status | `editorial.*`; `to_status` only on `editorial.status_changed`, where it is required |
| `git_repository` | `repository` (`url`, `path`, `branch`, `commit`) | `repository.*` |
| `studio` | `title`, editorial status and `editorial.*` events for Studio-owned Videos | `editorial.*` |

A request outside that authority is refused whole with 403 `inventory.field_not_authorized`; nothing is applied. Any authorized producer may create the item. An item created by `git_repository` has a null editorial status; the UI indicates that the producer has not reported one. The producer is the one the token belongs to; a `source` field in the body is a 422.

Every row is one artifact of the editorial pipeline, not only a handoff. `artifact_type` is `topic`, `research`, `concept`, `treatment`, `deliverable`, or `handoff`. Without it the stage is taken from the ID prefix when the item is created (`TOP-`, `RES-`, `CON-`, `TRT-`, `DEL-`, `PH-`); an ID with none of them and no `artifact_type` is a 422. `topic_id` links the artifact to its Topic so the dashboard can group them. Either producer may send both. They are set once: repeating the same value changes nothing, a different one is a 409 `inventory.link_conflict`, and a `topic_id` can be added to an item that has none.

When a Git producer reports editorial status, the inventory can display the producer's lifecycle value (the Video Editorial values include `draft`, `in_research`, `in_review`, `revision_required`, `approved`, `approved_for_handoff`, `on_hold`, `rejected`, `superseded`). Studio-owned Videos use Studio's own editorial and production state.

`observed_at` is required with `title` or `repository` and allowed only then. It is when the producer saw the value. The item keeps one observed time for the title and one for the repository, and a value observed before (or at the same instant as) the stored one is ignored, so a replayed old request cannot bring back an old title or commit. An ignored value is not an error: the answer is `unchanged`. Like event times, `observed_at` more than 5 minutes ahead is a 422.

For a status event that arrives late, `from_status` is the state the inventory held when the event was recorded, not the state before it in time. Such an event has `late = true` and never changes the item.

## `POST /v1/inventory`

`Authorization: Bearer vei_...`. One transaction per request.

```json
{
  "schema_version": 1,
  "package_id": "PH-FRACTAL-001",
  "package_revision": "1.10",
  "artifact_type": "handoff",
  "topic_id": "TOP-FRACTAL-001",
  "title": "Fractal",
  "observed_at": "2026-12-09T08:00:00Z",
  "repository": {"url": "...", "path": "...", "branch": null, "commit": "abc1234"},
  "events": [
    {"event_id": "ed-42", "kind": "editorial.status_changed",
     "occurred_at": "2026-12-09T08:00:00Z", "to_status": "approved_for_handoff", "detail": {}}
  ]
}
```

Limits: up to 100 events, ids up to 200 characters (`package_id` and `package_revision` may not contain `/`, and no text may contain NUL), `detail` as JSON without NaN or Infinity, `detail` up to 8 KiB, `occurred_at` with a time zone and at most 5 minutes in the future. Violations are 422 and nothing is applied. Statuses: `draft`, `not_ready`, `ready`, `rejected`, `cancelled`.

Answer: 201 when the item was created, else 200.

```json
{"result": "created", "package_id": "...", "package_revision": "...",
 "events": [{"event_id": "ed-42", "outcome": "recorded"}]}
```

| `result` | Meaning |
|---|---|
| `created` | The item is new |
| `updated` | A field changed or an event was recorded |
| `unchanged` | Nothing changed |
| `duplicate_event` | The request had events and all were already recorded |

An event `outcome` is `recorded`, `late`, or `duplicate`. Every accepted request sets that producer's sync time and writes one `inventory.registered` audit event in the same transaction.

### Replay and order

- An event is identified by `(producer, event_id)`. The same ID with the same payload is `duplicate` and changes nothing. The same ID with another payload is 409 `inventory.event_conflict`, and the whole request is refused.
- The editorial status is the status event with the greatest `(occurred_at, event_id)` (text order breaks ties), so the result does not depend on arrival order. An older event is stored with `late = true` and leaves the item as it is. A status may go back (`approved` to `draft`); history is kept.
- Each status event stores `from_status` (the status when it arrived) and `to_status`. `inventory_event` is append-only.
- The row is locked (`SELECT ... FOR UPDATE`) after an `INSERT ... ON CONFLICT DO NOTHING`, so parallel requests for one key end in one row.

## Reads

Owner session, both read only ([Owner API](owner-api.md)).

- `GET /v1/owner/inventory`: filters `editorial_status`, `engine_status` (each also accepts `none`), `producer` (who first saw the item, or `engine`), `artifact_type`, `topic_id`, `posisi`, `q` (literal text in ID and title), `page` (from 1) and `page_size` (1 to 100, default 25), `sort` (`package`, `title`, `editorial`, `updated`) and `order` (`asc`, `desc`, default `desc`). Without `sort`, newest first. The answer carries `total` (items matching the filters), `page`, `page_size`, and `total_capped`. Each item also has `updated_at`, the latest of its creation, registered producer syncs, and its workflow's last change. An `engine_status` or `posisi` filter is derived in Python, so the server looks at the newest 2000 matching rows only; past that `total_capped` is true and `total` is a lower bound. A page past the end is empty, not an error. Each item also carries `artifact_type`, `topic_id`, and `posisi`, where the item stands, taken from the first rule that fits: `terbit` (published), `di_engine` (accepted by intake), `siap_ke_engine` (`approved_for_handoff`, no intake), `belum_direview` (`in_review`, `revision_required`), `ditunda` (`on_hold`, `rejected`, `superseded`), `disetujui` (`approved`), `baru_dimulai` (`draft`, `in_research`), `hanya_di_git` (only a repository knows it), `belum_dilaporkan`. An item created from `intake_record` is a `handoff` with no Topic.
- `GET /v1/owner/inventory/{package_id}/{revision}`: the item and its timeline. The current read model reports `editorial_authority: "video_editorial"`; it does not distinguish Studio authority yet. 404 `inventory.not_found` for an unknown key.

One query model serves both. An item exists when a producer registered it, when the engine accepted it (`intake_record`), or both, joined on the key. An old package nobody registered still appears, without a backfill, and registering it later does not add a second row. The engine status is derived with `intake_status.derive`, the same function as the submitter's status.

## By Video

Since migration `0010` the inventory can also be read one row per Video. A Video is known to the engine (`video` with its family, from intake v2 or the backfill) and, before intake, only to a producer. Both end up as one row.

`POST /v1/inventory` accepts `schema_version` 2, which adds:

- `video_id`: the Video the artifact belongs to. Set once like `topic_id`: repeating it changes nothing, another value is a 409 `inventory.link_conflict`. A version 1 body that carries it is a 422.
- `labels`: up to 20 `{kind, id, title}` with `kind` `topic`, `series`, or `family`, a readable title for that ID. The producer contract grants this field only to `video_editorial` (403 `inventory.field_not_authorized` otherwise). Needs `observed_at`; a title observed before or at the stored time is ignored.

An artifact belongs to a Video when a producer sent its `video_id`, when intake accepted it as a package of that Video (`video_package`), or when its package ID is an alias of that Video (`video_alias`). The three are merged on `(package_id, package_revision)`, so an artifact two producers know is counted once. Items with no Video stay in the package list.

- `GET /v1/owner/videos`: filters `topic_id`, `series_id`, `family_id` (the Episode), `lang`, `format`, `final`; `page` and `page_size` (default and maximum 100). Sorted by Topic, Series, Episode number, then `video_id`. Each row carries the labels, `finalized_at`, `final_publication_id` (the upload that made it final; the dashboard offers the metadata panel there), `package_count`, and `latest`, the current artifact: the highest video revision, else the newest.
- `GET /v1/owner/videos/{video_id}`: the row, `revisions` (one per artifact, newest first), and `timeline`, the events of every artifact in order with the package each came from. 404 `inventory.video_not_found`.

The dashboard shows it under Inventaris, "Per Video": Videos grouped Topic, Series, Episode, and a detail page with the tabs Revisi, Jobs, QC, Approval, Publikasi, and Linimasa.

## Timeline

Producer events come from `inventory_event`. Engine events are read from the operational tables on each request and never copied; their ID is `<kind>:<primary key>` and is stable.

| Kind | Source |
|---|---|
| `intake.accepted` | `intake_record` |
| `workflow.finished` | `workflow_instance.completed_at` |
| `render.attempt_started`, `render.attempt_finished` | every `task_attempt` of the render and ffmpeg tasks |
| `qc.completed` | every `qc_result` |
| `approval.decided` | every `approval` |
| `publication.handoff` | `publication` |
| `publication.published`, `publication.retry_wait`, `publication.failed` | `audit_event` of the publication. A published upload with no audit event uses `publication_attempt.updated_at` and is marked `approximate` |

The dashboard shows `occurred_at` and `recorded_at`, the source of each event, and marks late records ("dicatat susulan") and approximate times ("perkiraan").

## Credentials

```bash
python -m ve_api.inventory_producers enroll --producer video_editorial --token-file /run/secrets/ve_inventory_token
python -m ve_api.inventory_producers revoke --producer video_editorial
```

Same behavior as `ve_api.submitters`: the token file is mode 0400, repeating the command changes nothing while the file holds a live token, `--rotate` revokes the older tokens, and only the producer name is printed. Supported producer names are `video_editorial`, `git_repository`, and `studio`. An intake token (`ves_`) is refused here, and an inventory token (`vei_`) is refused on intake and asset upload.

## Isolation

Inventory code is not imported by intake, the orchestrator, QC, approval, or publishing, and a test checks it. If the inventory tables are missing or its queries fail, those flows keep running.

## Not done

Producer adapters and any run on a host remain to be validated; the Video Editorial adapter is one optional Git integration.
