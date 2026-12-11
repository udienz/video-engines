# Studio

The Studio is the single editorial catalog and queue for Videos with `owner = studio` ([decision](../decisions/mvp-studio-module.md)). It is the `ve_api.studio` subpackage of the API and uses the same PostgreSQL. Videos with `owner = git` keep the Git catalog in `video-editorial`; a Video is never in both.

This page describes what is built. Shots are tracked in milestone M12.

## Built in S1: requests, presets, credentials

A request asks Studio to make a video: `{input_type, input_text, preset_key, mode?, language?, overrides?}` (contract `studio-request.v1`). `input_type` is `brief` or `raw_script`; the text is stored exactly as given and cannot change (database trigger).

| Route | Caller | Notes |
|---|---|---|
| `GET /v1/owner/studio/presets` | owner session | Active presets |
| `POST /v1/owner/studio/requests` | owner session, CSRF | Mode defaults to the preset's `gate_policy` |
| `GET /v1/owner/studio/requests/{id}` | owner session | |
| `POST /v1/studio/requests` | token, scope `request` | Mode is forced to `automatic`; `assisted` or `manual` is 422 `studio.mode_not_allowed` |
| `GET /v1/studio/requests/{id}` | token, scope `request` | |

`Idempotency-Key` is required (1 to 128 characters of `A-Za-z0-9._:-`). The same key and body again is a 200 replay with `replayed: true` and creates nothing. The same key with another body is 409 `studio.idempotency_conflict`. A new request answers 201, stores one `studio_task(kind=develop, status=queued)`, and writes the audit event `studio.request.created`. Nothing processes the task yet; the queue and runner protocol arrive in S2.

### Presets

`python -m ve_api.studio.presets sync --from <dir> --sha <video-editorial commit>` loads `config/presets/*.json` (contract `studio-preset.v1`). A repeat sync with the same files changes nothing; a preset whose file is gone becomes inactive.

### Credentials

Tokens start with `vsr_`, are stored as SHA-256, and carry one scope: `runner` or `request`. `make studio-runner` writes the runner token for the dev topology. For other tokens: `python -m ve_api.studio.credentials enroll --name <name> --scope request|runner --token-file <path>`; `revoke --name <name>` revokes them. A revoked or unknown token is 401; the wrong scope is 403.

## Built in S2: the editorial queue and the runner protocol

A runner is a non-AI process with a `runner` token. It claims a task, keeps a lease, fetches the files of the Video, uploads assets, and finishes the attempt. All routes are under `/v1/studio/runner` and use the contracts `studio-claim.v1` (the answer to a claim) and `studio-complete.v1` (the body of `complete`).

| Route | Behavior |
|---|---|
| `POST /claim?kinds=&wait=` | Claims the next `queued` task of the given kinds (default all) by priority and age, with `FOR UPDATE SKIP LOCKED`. Long-polls up to `wait` seconds (at most 30); 204 when there is none. The answer lists the files to place in the workdir (`materialize`) |
| `POST /attempts/{id}/heartbeat` | `{generation}`; extends the lease by 120 s. Answers `cancel_requested` |
| `GET /attempts/{id}/files/{sha256}?generation=` | The bytes of one file of the claim's list |
| `PUT /attempts/{id}/assets/{sha256}` | Upload one asset before `complete`; headers `X-VE-Generation` and `X-VE-Path`. Stored as artifact type `studio.asset` through the same code as `PUT /v1/assets` (`ve_api/asset_store.py`) |
| `POST /attempts/{id}/complete` | `{generation, files, usage, reports}`; checks and stores the files, marks the task `succeeded` |
| `POST /attempts/{id}/fail` | `{generation, failure_class, reason_code, detail}` |

State rules (`ve_api/studio/queue.py`):

- The lease is 120 seconds. A lease that ran out is closed as `retryable` (`lease.expired`) when the next `claim` or `heartbeat` runs; there is no timer.
- A task has a time limit per kind (`develop` 45 min, `revise` and `translate` 30, `package` and `discover` 15), told to the runner in the claim. The runner enforces it.
- `generation` is the attempt number. A call with the generation of an attempt that is closed or replaced is 409 `attempt.stale`.
- `retryable` goes back to `queued` with `not_before` of 2, 4, then at most 10 minutes. `input` and `fatal` go to `hold`, and so does a task that used all its `max_attempts` (2; `package` gets 3 when S4 creates it).

What `complete` accepts (`ve_api/studio/ingest.py`):

- Paths are relative, use `/`, have no empty, `.` or `..` segment, and start with `videos/<id>/`, `families/<slug>/`, `topics/`, `research/`, `concepts/`, or `story-treatments/`. Anything else is 422 `studio.path_invalid`.
- A file under `assets/` of a Video or Family (other than `ASSET-MANIFEST.md` and `assets/src/`) is an asset and must have been uploaded; every other file is a document of at most 2 MiB whose `body` matches its `sha256`.
- A task with a Video writes only to that Video and its Family (422 `studio.scope_not_allowed` otherwise). A task without a Video (`develop`, `discover`) may only create scopes that do not exist yet, at most one Video and one Family. The same rule applies to the path of an asset upload.
- A document gets a new version only when its content differs from its latest version; the same content again changes nothing.
- Documents of a Video are scoped `video`, of a Family `family` (by slug), and the topic-level folders `topic` (by file name).

## Not built yet

The Claude runner (S3), gates and handoff to intake (S4), the dashboard (S5), and the later shots. The tables for all of them exist since migration `0013` ([Data Model](data-model.md#studio)).
