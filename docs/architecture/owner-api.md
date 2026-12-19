# Owner API

- Status: Implemented for issues [#62](https://github.com/udienz/video-engines/issues/62) and [#45](https://github.com/udienz/video-engines/issues/45)
- Code: [`ve_api.routes`](../../services/api/src/ve_api/routes.py) (authoring), [`ve_api.operations`](../../services/api/src/ve_api/operations.py) (operations and the approval gate)
- Authentication: [Owner Access](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/owner-access.md), [Authentication and accounts](../runbooks/authentication.md)

Paths are as the API serves them; the ingress adds the `/api` prefix. Every route except the sign-in routes (`login`, `login/password`, `callback`, and the public `environment`) needs the owner session. Writes also need `Origin` and `X-CSRF-Token`. The full schema is at `/openapi.json`. Roles apply: `viewer` and `test` read only, and every route below marked owner-only is refused for them.

| Route | Does |
|---|---|
| `GET /v1/owner/environment`, `POST /v1/owner/login/password` | Public. What this host runs (mode, enabled methods, session length, production) and password sign-in ([Authentication](../runbooks/authentication.md)) |
| `GET /v1/owner/auth`, `POST /v1/owner/auth/password` | The auth state and policy bounds; turn the password method on or off (owner, recent OIDC login to turn it off) |
| `GET`/`POST /v1/owner/users`, `PATCH /v1/owner/users/{subject}`, `POST .../{subject}/reset-password`, `POST .../{subject}/sessions/revoke`, `GET`/`POST /v1/owner/users/invitations`, `DELETE .../invitations/{id}`, `POST /v1/owner/users/transfer-owner` | Owner-managed accounts: local passwords, roles, statuses, OIDC invitations, passphrase reset and session revocation ([Authentication](../runbooks/authentication.md)) |
| `POST /v1/owner/workflows`, `GET /v1/owner/workflows` | Create and list workflows |
| `GET`/`PUT /v1/owner/workflows/{id}/draft` | Read and save the draft (`ETag`, `If-Match`) |
| `POST .../publish`, `GET .../versions`, `POST .../rollback`, `POST .../instances` | [Workflow engine](workflow-engine.md) operations |
| `GET /v1/owner/summary` | Counts of active, waiting, and held work and online workers; storage readiness; the last scheduler pass |
| `GET /v1/owner/settings` | The effective settings, read only |
| `GET`/`POST /v1/owner/destinations`, `PATCH /v1/owner/destinations/{id}` | Publishing destinations with their readiness (`ready`, `disabled`, `credential_missing`, `credential_rejected`); add one, rename it, enable or disable it |
| `PATCH /v1/owner/destinations/{id}` with `auto_private` | The opt-in for automatic private uploads on that destination, off when created ([Automatic Private Handoff](automatic-private-handoff.md)) |
| `PATCH /v1/owner/destinations/{id}` with `defaults` | Values for what the handoff leaves empty (license, embeddable, public statistics, synthetic media, made for kids). A null value removes one |
| `PUT`/`DELETE /v1/owner/destinations/{id}/credential` | Set or clear the credential of a destination. Write only: no route returns it |
| `GET /v1/owner/credentials`, `PUT`/`DELETE /v1/owner/credentials/{name}` | The service credentials the owner can set (Telegram bot token, notification webhook URL, restic password, Google OAuth client ID and secret, Pexels and Pixabay keys, and the image router key `studio.image_api_key`) and whether each is present; for the restic password, whether its file copy and its outside copy are as new as the value |
| `POST /v1/owner/credentials/{name}/confirm` | The owner says a copy of the restic password exists outside the server. Only for credentials that need copies |
| `POST /v1/owner/destinations/{id}/connect`, `GET /v1/owner/oauth/callback` | Start the Google login for a YouTube destination (answers the address to follow) and receive the browser coming back. Only from the public address. The callback always ends on the settings page |
| `POST /v1/owner/publications/{id}/retry` | Try a failed upload again. Needs a reason; may bring a new `publish_at` |
| `POST /v1/owner/publications/{id}/resolve` | Record what the channel shows for an `UNCERTAIN` upload: `uploaded: false`, or `uploaded: true` with `remote_id`. Needs a reason ([Video Finality](video-finality.md#uncertain-uploads)) |
| `POST /v1/owner/publications/{id}/thumbnail/retry` | Try a failed thumbnail of a published video again, without uploading it twice. Needs a reason |
| `GET /v1/owner/vault` | Whether the encryption key is installed. Without it, credentials are refused (`credential.vault_unavailable`) |
| `GET /v1/owner/managed-settings`, `PUT /v1/owner/managed-settings/{key}` | Settings edited in the dashboard (intake, notifications, the `VE_EXEC_*` values, and the time limit of each task class), in groups, with their stored, environment, and effective values. A `null` value clears the stored one. The execution model's own bounds apply (`setting.invalid`); `studio.publish.privacy` accepts `private` only (`studio.publish_privacy_not_allowed`). Group "Studio: Produksi": `studio.image.*`, `studio.render.renderer`, `studio.tts.*` ([Studio](studio.md#production-settings)); a voice value outside the lists is `setting.invalid`, one that does not fit the stored engine is `studio.tts_combination_invalid` |
| `GET /v1/owner/production-options` | The values the Studio production settings accept, for the dashboard's dropdowns: `voice_engines` (`engine`, its one `model`, its `voices`, `uses_nfe`), `nfe_min`, `nfe_max`, `nfe_default`, `renderers`, `image_strategies`. They are the constants the settings are checked against |
| `POST /v1/owner/image-router/test` | Asks the saved image router for `GET {studio.image.base_url}/models` with the saved key: `{outcome, error_code, models}`. Error codes `image.base_url_missing`, `image.key_missing`, `image.key_unreadable`, `image.unreachable`, `image.key_rejected`, `image.http_error`, `image.bad_response`; the router's own text is never returned. Audit `studio.image_router.tested` (outcome and count only). See [Studio](studio.md#production-settings) |
| `GET /v1/owner/studio/schedules`, `POST /v1/owner/studio/schedules/{key}/activate`, `POST /v1/owner/studio/schedules/{key}/shadow` | Studio schedules with key, cron, preset, mode, shadow, next occurrence, and where their next Videos stop (`stop_at`); turn one real (audit `studio.schedule.activated`) or back to shadow (`studio.schedule.shadowed`). 409 `studio.schedule_unchanged`, 404 `studio.schedule_not_found`. See [Studio](studio.md#autonomy-stop_at-and-the-schedule-switch) |
| `GET /v1/owner/instances`, `GET /v1/owner/instances/{id}` | Productions with title, output size, and current task (`active=true` keeps what is unfinished or awaits a decision; `package_id=` keeps one package's productions); their task graph |
| `GET /v1/owner/tasks`, `GET /v1/owner/tasks/{id}` | Tasks (for example `state=HOLD`), attempts, inputs, outputs |
| `POST /v1/owner/tasks/{id}/retry`, `.../cancel`, `POST /v1/owner/instances/{id}/cancel` | [Task execution](task-execution.md) controls. Retry requires a reason. The same action restarts an eligible owner-cancelled task |
| `GET /v1/owner/workers`, `GET /v1/owner/artifacts` | Workers with online state, heartbeat times, and fresh CPU and memory telemetry; artifact records |
| `GET /v1/owner/artifacts/{id}/content` | The bytes of a promoted artifact, with `Range` |
| `GET /v1/owner/inventory`, `GET /v1/owner/inventory/{package_id}/{revision}` | Read only. Every package the engine or a producer knows, with its editorial and engine status, filters, and numbered paging with a total; one item with its timeline. See [Inventory](inventory.md) |
| `POST /v1/owner/publications/{id}/metadata`, `GET /v1/owner/publications/{id}/metadata` | Change the agreed fields of a published YouTube video once per idempotency key (CSRF and owner session); read what YouTube shows now and the history of changes. See [Publishing Adapters](publishing-adapters.md) |
| `GET /v1/owner/videos`, `GET /v1/owner/videos/{video_id}` | Read only. One row per Video in Topic, Series, Episode order, filters `topic_id`, `series_id`, `family_id`, `lang`, `format`, `final`; one Video with its revisions and the timeline of all its artifacts. See [Inventory](inventory.md#by-video) |
| `PUT /v1/owner/visual-assets/objects/{sha256}`, `GET`/`POST /v1/owner/visual-assets`, `GET /v1/owner/visual-assets/{asset_id}`, `POST .../{asset_id}/versions`, `GET .../versions/{version_id}`, `GET .../versions/{version_id}/content`, `POST .../versions/{version_id}/checksum`, `POST .../versions/{version_id}/approve|quarantine|deprecate` | The visual asset registry: upload the bytes of one file, register an asset with its first version, append a version, search by text, category, tag, format and status with cursor paging, read a version and its files and validations, serve the bytes with a safe content type, recompute the checksum as a technical validation, and review a version. The same bytes return their artifact and their version, never a second one. See [Data model](data-model.md#visual-asset-registry) |
| `POST .../work/imports/preflight`, `POST`/`GET .../work/imports`, `GET .../work/imports/{batch_id}`, `POST .../work/imports/{batch_id}/retry|cancel` | Import work: check a manifest before anything is read, then start, list, read, retry the failed items of, or cancel a batch. A repeat of the `Idempotency-Key` returns the same batch |
| `POST .../work/versions/{version_id}/preview`, `GET .../work/versions/{version_id}/preview`, `GET .../work/previews/{job_id}/content/{kind}` | Render a preview through the production render workers (2D or 3D), read the newest one of a version, and serve its video, `poster` or `contact` sheet. A finished preview is reused by fingerprint unless `force` is set |
| `POST .../work/versions/{version_id}/validate`, `GET .../work/jobs`, `GET .../work/jobs/{job_id}`, `GET .../work/jobs/{job_id}/events`, `POST .../work/jobs/{job_id}/pause|resume|retry|cancel` | Queue a technical or visual validation, list and read jobs with their event log, and control one job |
| `GET`/`POST .../work/schedules`, `PATCH`/`DELETE .../work/schedules/{schedule_id}` | Cron schedules in Asia/Jakarta that create a job; enable or disable, change the cron, remove one |
| `GET .../work/status` | What the coordinator sees: the resource gate and why it defers, the effective limits, registry and queue counts, and whether jobs are enabled |
| `GET /v1/owner/audit` | Audit events, filterable by entity, each traced to its production when it has one |
| `PATCH /v1/owner/destinations/{id}` takes `auto_private`, the opt-in for automatic private uploads. `GET /v1/owner/reviews` (each item lists `credits` of stock pictures in the bundle, or `credits_error`, and `studio_video_id` when Studio owns the Video; filters `video_id`, `studio` (true: Studio-owned only, false: the others), and `artifact_id`), `POST /v1/owner/approvals` (may carry `qc_override: true` and a required `reason` to approve despite failed QC), `POST /v1/owner/publications` (may carry `overrides`, what the owner edited, and `publish_at`, a time with a zone; a refused plan undoes the handoff) | [QC review, approval, and handoff](qc-and-approval.md) |

Errors use the shared shape with a stable `code`. Lists are pages of at most 100 items; `next` is the `before` value of the following page. Workflows, productions, tasks, and reviews are limited to the workflows the signed-in owner created. Workers, artifacts, and audit events are installation-wide, which is right for a single owner only.

Task responses list the `actions` the engine allows, so clients do not copy the state rules. `server_time` lets a client compute heartbeat age without trusting its own clock.

Artifact content is shown inline only for a fixed list of video, audio, and image types. Everything else downloads as `application/octet-stream`, because the stored media type comes from a worker or a submitter. Responses carry `nosniff` and a sandbox content security policy.

## Owner authentication smoke checks

Use the ingress origin for `/api/v1/owner/login` and confirm
`/api/v1/owner/session` returns 200 after signing in. An unauthenticated
`POST /api/v1/owner/workflows` with a valid JSON body must return 401.
Use the protected POST as the authentication probe.
