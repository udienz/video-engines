# Inventory

- Status: Implemented and tested. Not validated on a host; no credential is enrolled and no producer sends yet.
- Code: [`ve_api.inventory`](../../services/api/src/ve_api/inventory.py) (producer route), [`ve_api.inventory_register`](../../services/api/src/ve_api/inventory_register.py), [`ve_api.inventory_query`](../../services/api/src/ve_api/inventory_query.py), [`ve_api.inventory_owner`](../../services/api/src/ve_api/inventory_owner.py), [`ve_api.inventory_producers`](../../services/api/src/ve_api/inventory_producers.py)
- Tables: [Data Model](data-model.md#inventory)

The inventory lists every editorial package and what happened to it, from handoff to the published video. Video Engines only gathers and shows it. The editorial process stays with Video Editorial.

```
AI agents -> GitHub -> Video Editorial / Git Repository scanner -> POST /v1/inventory -> PostgreSQL -> dashboard
```

Exactly two producers may register: `video_editorial` and `git_repository`. AI agents have no credential and no path to the route. The inventory is read-only in the dashboard.

## Who writes what

One row per `(package_id, package_revision)`, compared as exact text (`1.1` and `1.10` are two items). Each field has one authority.

| Producer | May write | Event kinds |
|---|---|---|
| `video_editorial` | `title`, editorial status | `editorial.*`; `to_status` only on `editorial.status_changed`, where it is required |
| `git_repository` | `repository` (`url`, `path`, `branch`, `commit`) | `repository.*` |

A request outside that authority is refused whole with 403 `inventory.field_not_authorized`; nothing is applied. Either producer may create the item. An item created by `git_repository` has a null editorial status, shown as "Belum dilaporkan Video Editorial". The producer is the one the token belongs to; a `source` field in the body is a 422.

Every row is one artifact of the editorial pipeline, not only a handoff. `artifact_type` is `topic`, `research`, `concept`, `treatment`, `deliverable`, or `handoff`. Without it the stage is taken from the ID prefix when the item is created (`TOP-`, `RES-`, `CON-`, `TRT-`, `DEL-`, `PH-`); an ID with none of them and no `artifact_type` is a 422. `topic_id` links the artifact to its Topic so the dashboard can group them. Either producer may send both. They are set once: repeating the same value changes nothing, a different one is a 409 `inventory.link_conflict`, and a `topic_id` can be added to an item that has none.

The editorial status is the lifecycle of Video Editorial in lower case: `draft`, `in_research`, `in_review`, `revision_required`, `approved`, `approved_for_handoff`, `on_hold`, `rejected`, `superseded`.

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
- The editorial status is the status event with the greatest `(occurred_at, event_id)` (text order breaks ties), so the result does not depend on arrival order. An older event is stored with `late = true` and leaves the item as it is. A status may go back (`ready` to `draft`); history is kept.
- Each status event stores `from_status` (the status when it arrived) and `to_status`. `inventory_event` is append-only.
- The row is locked (`SELECT ... FOR UPDATE`) after an `INSERT ... ON CONFLICT DO NOTHING`, so parallel requests for one key end in one row.

## Reads

Owner session, both read only ([Owner API](owner-api.md)).

- `GET /v1/owner/inventory`: filters `editorial_status`, `engine_status` (each also accepts `none`), `producer` (who first saw the item, or `engine`), `artifact_type`, `topic_id`, `posisi`, `q` (literal text in ID and title), `page` (from 1) and `page_size` (1 to 100, default 25). Newest first. The answer carries `total` (items matching the filters), `page`, `page_size`, and `total_capped`. Each item also has `updated_at`, the latest of its creation, the two producers' syncs, and its workflow's last change. An `engine_status` or `posisi` filter is derived in Python, so the server looks at the newest 2000 matching rows only; past that `total_capped` is true and `total` is a lower bound. A page past the end is empty, not an error. Each item also carries `artifact_type`, `topic_id`, and `posisi`, where the item stands, taken from the first rule that fits: `terbit` (published), `di_engine` (accepted by intake), `siap_ke_engine` (`approved_for_handoff`, no intake), `belum_direview` (`in_review`, `revision_required`), `ditunda` (`on_hold`, `rejected`, `superseded`), `disetujui` (`approved`), `baru_dimulai` (`draft`, `in_research`), `hanya_di_git` (only a repository knows it), `belum_dilaporkan`. An item created from `intake_record` is a `handoff` with no Topic.
- `GET /v1/owner/inventory/{package_id}/{revision}`: the item, its timeline, and `editorial_authority: "video_editorial"`. 404 `inventory.not_found` for an unknown key.

One query model serves both. An item exists when a producer registered it, when the engine accepted it (`intake_record`), or both, joined on the key. An old package nobody registered still appears, without a backfill, and registering it later does not add a second row. The engine status is derived with `intake_status.derive`, the same function as the submitter's status.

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

Same behavior as `ve_api.submitters`: the token file is mode 0400, repeating the command changes nothing while the file holds a live token, `--rotate` revokes the older tokens, and only the producer name is printed. An intake token (`ves_`) is refused here, and an inventory token (`vei_`) is refused on intake and asset upload.

## Isolation

Inventory code is not imported by intake, the orchestrator, QC, approval, or publishing, and a test checks it. If the inventory tables are missing or its queries fail, those flows keep running.

## Git sources and the scanner

The owner lists Git repositories in the dashboard (page "Sumber Git", API `/v1/owner/inventory/sources`). Each source has its own URL, branch, interval (or manual only), and its own credential: an HTTPS token or an SSH key, sealed with the service credential key, write-only, never returned, bound to that source. A public source needs none. There is no global credential. Adding, changing, deleting, and every credential change and sync request is audited.

The [inventory scanner](../../services/inventory-sync/README.md) runs the sources that are due or were asked for ("Sinkronkan sekarang") and registers what it finds as the `git_repository` producer. Because `title` and the editorial status belong to `video_editorial`, an item that only Git has shows no title and "Belum dilaporkan Video Editorial", and its position is "Hanya di Git" until Video Editorial reports it. `revision` is taken from the file when it has one; Topics, research, concepts and treatments usually have none, so they are registered with revision `1`.

## Not done

The Video Editorial adapter (it lives in the Video Editorial repository and is the only writer of titles and editorial status), enrolling credentials outside the dev stack, and any run on the VM `development`.
