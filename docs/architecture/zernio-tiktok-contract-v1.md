# Zernio TikTok contract v1

- Contract version: `zernio-tiktok-contract-v1` (matrix version 1), frozen 2026-12-30.
- Status: frozen input for Z2, Z3, Z3.1 and Z4. No live Zernio or TikTok call was made for this version.
- Mandate: `VE-TIKTOK-ZERNIO-COORDINATOR.md` revision 5, SHA-256 `f206c1b0a888d380f9ac66e9c227c15142a6df65b83214149e26b6dac997a92d`, sections 2, 3, 4, 5.1, 5.1.1, 5.2, Z1.
- Baseline: engine `origin/main` `7291254dae3d1cd7c1190c41dfb5cd59470af509`; Z0 audit commit `85e80214179dc1caa9acb54f6af20bd8db2c757f`.
- Companion documents: [publishing-adapters.md](publishing-adapters.md), [zernio-z0-audit.md](zernio-z0-audit.md).

## 1. Fixed decisions

These are binding and are not reopened in Z2/Z3:

1. Official Python SDK API v2 (`from zernio import Zernio`, `client.v2.*`) for all API operations.
2. MP4 transfer uses a separate HTTPX client with streaming `PUT` to the presigned upload URL; no SDK upload helper, no full-file read.
3. Scheduling, retries, backoff, lease and recovery belong to the orchestrator. An unscheduled approval is valid for 24 hours; a scheduled one is valid until 24 hours after its publish time, then fails with `publish.schedule_passed`. SDK retries are disabled (`v2={"max_retries": 0}`).
4. Native TikTok is `DISABLED_BY_OWNER`: no native app check, no native credentials, no native token refresh, no native fallback.
5. Automatic Zernio sending has no separate flag: it is enabled whenever the global publishing gate (`VE_PUBLISHING_ENABLED`) allows publishing, the Zernio API key is stored, and the destination has a valid Zernio binding and connection. The proposed managed key `publish.tiktok.zernio.enabled` was removed on 2026-12-31; no old native values are copied. Native TikTok stays `DISABLED_BY_OWNER`.
6. No MCP, no alternative REST client, no fallback credential from environment (`ZERNIO_API_KEY`/`LATE_API_KEY` are never read by engine code).
7. Sending a real post or transferring real media is not authorized by this contract; that needs a later pilot mandate.

## 2. Locked SDK for Z3

Verified from the official PyPI wheel downloaded outside the repo on 2026-12-30 (temporary directory `/tmp/zernio-wheel.*`, no repository change):

| Item | Value |
|---|---|
| Distribution | `zernio-sdk` from PyPI (`zernio_sdk-1.6.483-py3-none-any.whl`) |
| Locked version | **`1.6.483`** (satisfies `>=1.6.2`; pin exactly in Z3) |
| Source | <https://pypi.org/project/zernio-sdk/>, repository <https://github.com/zernio-dev/zernio-python> |
| License | Apache-2.0 (metadata `License: Apache-2.0`, Apache classifier) |
| Requires-Python | `>=3.10` (classifiers include 3.13) |
| Runtime dependencies | `httpx>=0.27.0`, `pydantic[email]>=2.0.0`, `typing-extensions>=4.12.0` |
| Import layout | `zernio` re-exports `late`; v2 implementation lives in `late/v2` |
| Construct | `Zernio(api_key=secret, v2={"timeout": 15, "max_retries": 0})` |

Z3 must pin this version, update `services/orchestrator/pyproject.toml` and `uv.lock` only (never all workers), and report any resolver conflict instead of downgrading shared libraries. `max_retries=0` is passed explicitly in code; empty/blank secrets are rejected with `ValueError("zernio.credential_missing")` before the constructor. Never read `ZERNIO_API_KEY` or `LATE_API_KEY`.

### 2.1 Verified SDK signatures (wheel 1.6.483)

Every method accepts `**options: Unpack[CallOptions]`; `idempotency_key` and `timeout` are passed through `options`, not as named parameters of the generated methods. `CallOptions` keys: `headers`, `idempotency_key`, `timeout`, `cancel`, `max_retries`, `deadline`, `on_attempt`, `on_response`.

| Purpose | Verified Python call | HTTP | Notes |
|---|---|---|---|
| List profiles | `client.v2.profiles.list_profiles(query=None, **options)` `-> ListProfilesResponse`; `list_profiles_all` | `GET /v2/profiles` | Check key scope and all pages. |
| Create profile | `client.v2.profiles.create_profile(*, body: CreateProfileBody, **options)`; `body={"name": ...}` | `POST /v2/profiles` | Pass persistent `idempotency_key=`. |
| Create connection | `client.v2.connections.create_connection(*, body: CreateConnectionBody, **options)` | `POST /v2/connections` | Save connection ID before redirect. |
| Get connection | `client.v2.connections.get_connection(*, connection_id: str, **options)` | `GET /v2/connections/{connectionId}` | Authoritative status/accountIds. |
| Complete connection | `client.v2.connections.complete_connection(*, connection_id: str, body: CompleteConnectionBody, **options)`; `body={"optionIds": [...]}` | `POST /v2/connections/{connectionId}/complete` | Only when status is `awaiting_selection` with verified options; TikTok normally completes at login. |
| List accounts | `client.v2.accounts.list_accounts(*, query: ListAccountsQuery \| None = None, **options)`; `list_accounts_all` | `GET /v2/accounts` | Query `{"platform": "tiktok"}`, cursor pagination; never pick the first item. |
| Publishing limits | `client.v2.accounts.get_publishing_limits(*, account_id: str, query: {"mediaType": "video"} \| None = None, **options)` | `GET /v2/accounts/{accountId}/publishing-limits` | Read `canPostMore`, `privacyLevels`, `postingLimits`, `commercialContentTypes`. |
| Create upload | `client.v2.media.create_media_upload(*, body: CreateMediaUploadBody, **options)`; `body={"filename": str, "contentType": "video/mp4", "size": number}` | `POST /v2/media/uploads` | Response 201 `{id, uploadUrl, url, expiresIn}`. Pass persistent key. |
| Transfer bytes | External HTTPX streaming `PUT` (section 5.1.1) | presigned storage URL | No API key, no cookies, no redirects. |
| Complete upload | `client.v2.media.complete_media_upload(*, upload_id: str, **options)` | `POST /v2/media/uploads/{uploadId}/complete` | 200 `{url, status:"completed"}`; 404 while storage has not seen the file yet. |
| Validate post | `client.v2.posts.validate_post(*, body: ValidatePostBody, **options)` | `POST /v2/posts/validations` | Same body as create; inspect `valid`, `issues`, `destinations[].tiktokDirectPost.canPublish`; reserves nothing. |
| Create post | `client.v2.posts.create_post(*, body: CreatePostBody, **options)` with `idempotency_key=...` | `POST /v2/posts` | 201 scheduled/draft; 202 due-now with `Location: /v2/jobs/job_post_{postId}`. |
| Get job | `client.v2.jobs.get_job(*, job_id: str, **options)` | `GET /v2/jobs/{jobId}` | Job ID is `job_post_{postId}` for post creation. The final `status` is `succeeded` or `failed` (confirmed on the first live post, 2026-12-30). Do not use `wait_for_job`. |
| Get post | `client.v2.posts.get_post(*, post_id: str, query={"include": "platformOptions"} \| None = None, **options)` | `GET /v2/posts/{postId}` | Read leg status, `platformPostId`, `platformPostUrl`, `publicPostUnconfirmed`, `deferral`, `hold`. |

Forbidden: `client.posts`, `client.accounts`, `client.media` (v1 legacy), `/v1/media/presign`, `tiktokSettings`, `platformSpecificData`, `client.v2.wait_for_job`/`await_for_job` in engine code, and any MCP or direct REST fallback.

### 2.2 Error surface

SDK raises `zernio.v2.ZernioV2Error` with `status`, `code`, `type`, `message`, `param`, `issues`, `accepted`, `details`, `retryable`, `request_id`, `doc_url`. Never print or store raw exceptions; map only allowed fields into stable engine codes.

| HTTP | Important Zernio codes | Engine interpretation |
|---|---|---|
| 400 | `invalid_field_value`, `missing_required_field`, `unknown_field`, `invalid_resource_state`, `platform_api_error` | Definite refusal; fix input, no automatic resend. |
| 401 | `invalid_credentials`, `reconnect_required` | Key/connection invalid; block account, ask owner to reconnect/rotate key. |
| 402 | `payment_required`, `insufficient_balance`, `usage_limit_reached`, `account_deletion_scheduled` | Billing blocker; separate notice, no retry loop. |
| 403 | `insufficient_permissions`, `account_not_enabled_for_posting`, `account_read_only`, `invalid_resource_state` | Account cannot post; block target with recovery text. |
| 404 | `account_not_found`, `post_not_found`, `resource_not_found` | Missing/invisible resource; on complete-upload 404 retry bounded as not-yet-stored. |
| 409 | `duplicate_content`, `idempotency_conflict`, `account_reconnect_required`, `account_parked`, `invalid_resource_state` | Check `details.existingPostId` for duplicate only when present; never recreate blindly. |
| 412 | `account_scope_missing`, `invalid_resource_state` | Permission/scope precondition; owner action. |
| 413 | `payload_too_large` | File or request too large; no retry. |
| 422 | `account_restricted`, `idempotency_key_reused`, `platform_api_error` | Same key with different body or restricted account; stop with specific reason. |
| 429 | `rate_limited`, `platform_api_error` | Respect `Retry-After` (orchestrator owns wait); no SDK retry. |
| 500/502/503/504 | `internal_error`, `platform_api_error`, `provider_unavailable`, `temporarily_unavailable` | After create intent: ambiguous; mark uncertain and reconcile read-only. Before intent: orchestrator schedules limited retry. |

## 3. Identifiers and ownership

| Name | Type | Source | Separation rule |
|---|---|---|---|
| `local_destination_id` | engine UUID/int | engine DB | Never sent to Zernio. |
| `local_account_id` | engine UUID/int | engine DB | Local publishing account row; maps to one Zernio profile + TikTok account binding. Never sent as `accountId`. |
| `zernio_profile_id` | opaque string | `profiles.list_profiles/create_profile` `id` | Stored per environment/profile choice; verified before reuse. |
| `zernio_connection_id` | opaque string | `connections.create_connection` `id` | Temporary login transaction ID; stored before browser redirect. |
| `zernio_account_id` | opaque string | `connections.get_connection.accountIds[]` / `accounts.list_accounts.data[].id` | The value sent in `platforms[].accountId`; re-verified against connection and listing. |
| `zernio_upload_id` | opaque string | `media.create_media_upload.id` | Persisted before PUT; reused for complete/reconciliation. |
| `zernio_media_url` | HTTPS URL | `media.complete_media_upload.url` | Only from complete; never the presigned `uploadUrl`; sensitive until used. |
| `zernio_post_id` | opaque string (24-hex-like in docs) | `posts.create_post.id` | Idempotency/reconciliation key; `job_post_{id}` derives the job ID. |
| `zernio_job_id` | string `job_post_{postId}` | `create_post` `Location` header / docs | Owned by engine; polled with `jobs.get_job`. |
| `tiktok_post_id` | platform ID (opaque string) | `posts.get_post` `platforms[].platformPostId` | Format is platform-defined; on Business app with `publicPostUnconfirmed=true` this may be a publish ID and the post may not be public. Do not parse or assume numeric. |
| `tiktok_post_url` | HTTPS URL or null | `platforms[].platformPostUrl` | May be null shortly after publish; `post.tiktok.url_resolved` webhook can fill later. Not proof of public visibility alone. |

Never reuse `business_id` for Zernio IDs. Native account columns stay untouched and inactive.

## 4. Authorization and secrets

- API key format `sk_` + 64 hex; sent only as `Authorization: Bearer <key>` by the SDK to `https://api.zernio.com/v2`.
- Key is read server-side from the vault write-only entry via the Zernio credential provider; no owner API readback, no UI display, no environment fallback, no logs.
- EPA/HTTPX transfer client: separate `httpx` client, TLS verification on, no Authorization/cookie headers, no redirects; validate `uploadUrl` is HTTPS and not localhost/private/link-local before PUT.
- Never log signed URLs, tokens, headers or raw bodies. Sanitize HTTPX exceptions and `ZernioV2Error` before logging (`request_id` allowed, `message` only after URL/secret scrubbing).
- Connection start verifies profile ownership and platform; `reconnectAccountId` comes only from server binding.

## 5. Request payload (sanitized example)

Validated against `CreatePostBody`/`TiktokDestination`/`TikTokPlatformOptions` in wheel 1.6.483. Idempotency-Key is sent as header by the SDK via `idempotency_key=`.

```json
{
  "content": "Final caption with credits and #hashtags",
  "mediaItems": [
    {"type": "video", "url": "https://media.zernio.com/temp/{upload-id}.mp4"}
  ],
  "platforms": [
    {
      "platform": "tiktok",
      "accountId": "{zernio-account-id}",
      "platformOptions": {
        "privacyLevel": "PUBLIC_TO_EVERYONE",
        "draft": false,
        "allowComment": true,
        "allowDuet": true,
        "allowStitch": false,
        "contentPreviewConfirmed": true,
        "expressConsentGiven": true,
        "videoMadeWithAi": false,
        "commercialContentType": "none",
        "videoCoverTimestampMs": 1000
      }
    }
  ],
  "publishNow": true,
  "externalId": "{opaque-intent-id}"
}
```

Not sent on create post: `scheduledFor`, `timezone`, `queuedFromProfile`, `queueId`, `profileId`, `requiresApproval`, `isDraft`, `title`, `visibility`, `tags`, `hashtags`, `mentions`, `metadata`, `recycling`, `customContent`, `customMedia`, per-destination `scheduledFor`, `thumbnailUrl` (unless owner selects a custom cover; pilot leaves empty), `photoCoverIndex`, `description`, `autoAddMusic`, `musicSoundInfo`, `videoOriginalSoundVolume`, `locationId`, `locationName`, `isAdsOnly`, and `mediaItems[].subtitles`/`altText`/`thumbnail` extra media metadata. Schedule is held by the engine; caption hashtags/mentions are text inside `content`.

## 6. Field delta matrix (section 5.2 vs wheel 1.6.483/docs)

Comparison covers top-level `CreatePostBody`, `PostMediaItemInput`, `tiktokDestination`, all `TikTokPlatformOptions` nested fields (`musicSoundInfo.*`), `CreateConnectionBody`, `CompleteConnectionBody`, `CreateMediaUploadBody`, `CreateProfileBody`, `ListAccountsQuery`, `GetPublishingLimitsQuery`, and response fields (`tiktokPostLeg`, `PostValidation`, publishing limits).

- **No new publication field requires an owner decision.** Every field in wheel 1.6.483 either matches the section 5.2 matrix or is explicitly in a "not sent" row. The matrix in `docs/architecture/publishing-adapters.md` is updated with version `zernio-tiktok-contract-v1`, date 2026-12-30, and links here.
- Schema fields present but intentionally not sent by engine choice (already agreed categories): `title`, `visibility`, `tags`, `hashtags`, `mentions`, `metadata`, `recycling`, `scheduledFor`, `timezone`, `queuedFromProfile`, `queueId`, `profileId`, `requiresApproval`, `isDraft`, destination `customContent`/`customMedia`/`scheduledFor`; media `fileId`/`accountId`/`filename`/`size`/`mimeType`/`width`/`height`/`title`/`altText`/`duration`/`thumbnail`/`subtitles`; TikTok options `photoCoverIndex`, `description`, `autoAddMusic`, `musicSoundInfo.musicSoundId/musicSoundVolume/musicSoundStart/musicSoundEnd`, `videoOriginalSoundVolume`, `locationId`, `locationName`, `isAdsOnly`.
- **Schema note for owner awareness (not a new field to send):** `mediaItems[].subtitles` exists in v2 but Zernio documents TikTok as ignoring subtitles (other platforms consume them), and section 5.2 already says subtitles are not sent. No action; recorded so Z3/Z4 do not accidentally add it.
- **Response-only fields** read for decisions, not sent: `platforms[].status`, `platformPostId`, `platformPostUrl`, `publicPostUnconfirmed`, `deferral` (`tiktok_minute_cap`, `tiktok_daily_cap`), `hold.reason`, `error`, `warnings`, `valid`, `issues`, `destinations[].tiktokDirectPost`, limits `canPostMore`, `privacyLevels[].value/label`, `postingLimits.maxVideoDurationSec`, `interactionSettings.allow_comment/allow_duet/allow_stitch.{enabled,required,default,label}`, `commercialContentTypes[].{value,label,requires}`.
- **Connection/media/upload request fields** match section 5.2: `name`; `platform`, `profileId`, `scopes`, `redirectUrl`, `reconnectAccountId`; `optionIds`; `filename`, `contentType`, `size`; `include=platformOptions` on get post. `CompleteConnectionBody` also has `googleAccountId`, `acknowledgeLiveOnAnotherApp`, `completionToken`; not used for TikTok.
- **Pilot verification items (proven only from docs/wheel, not live):** exact video ID format and public URL timing, `externalId` support on create/list reconciliation, `publicPostUnconfirmed` transition, `post.tiktok.url_resolved`, real response of `POST /v2/posts/validations` on TikTok, actual duration/size limits on Zernio's TikTok lane (docs say 4 GB/10 min; conservative pilot limit remains 287,600,000 bytes per section 5.2), and timeout behavior without post ID. These need the pilot, not code guesses.

## 7. Upload and publication state machine

Upload:

1. `UPLOAD_REQUESTED`: persist deterministic persistent key before `media.create_media_upload`; store `zernio_upload_id` on 201.
2. `UPLOAD_URL_READY`: validate HTTPS host; stream `PUT` with HTTPX in <=1 MiB chunks, `Content-Type: video/mp4`, `Content-Length` actual bytes, timeouts bounded by lease; verify byte count and SHA-256 after.
3. `UPLOAD_PUT_AMBIGUOUS`: on timeout/network error after PUT start, do not request a new URL while a publish intent could be uncertain; retry same upload/complete or re-verify existing upload state through SDK.
4. `UPLOAD_COMPLETE_PENDING`: `media.complete_media_upload(upload_id=...)`; 404 means storage has not seen it yet (bounded retry next pass, never create post).
5. `UPLOAD_CONFIRMED`: persist returned `url`/`status=completed`; this URL is the only media URL for validation and post.

Publication:

1. `INTENT_COMMITTED`: persist persistent post idempotency key + payload digest + `externalId` before create; only once per attempt generation.
2. `CREATE_SENT`: `posts.create_post(body=..., idempotency_key=persistent_key)`; response 201 means scheduled/not yet published; 202 means due-now job `job_post_{postId}`.
3. `JOB_PENDING` / `PROCESSING`: poll `jobs.get_job` and `posts.get_post(include=platformOptions)` on orchestrator schedule; respect `deferral`, `hold`, `uploading`, `pending`; never mark published on 202.
4. `PUBLISHED`: leg `status=published` with `platformPostId`; if `publicPostUnconfirmed=true` record `PUBLISHED_UNCONFIRMED_PUBLIC` (uncertain public visibility, no automatic resend) until ID arrives. `platformPostUrl` may still be null; URL resolution is separate.
5. `FAILED_DEFINITE`: definite 4xx refusal (`invalid_field_value`, auth/permission/billing, duplicate without resolution); record stable code, no automatic payload change.
6. `UNCERTAIN`: timeout, lost response, crash after intent, or 5xx/ambiguous create result. Block any second create (even across restart); reconcile read-only using persisted post ID if received, else persisted key/read-only listing when supported; operator resolution required if still unknown. Never fall back to another method.

## 8. Idempotency keys

- Persistent, engine-generated, stored before the request; never random-per-retry SDK default.
- Distinct keys per operation kind (profile create, media upload, post create); same key only for the same logical operation and identical body.
- Same key + same body returns first answer (24h retention per credential/operation; post keys also per user across credentials); same key + different body -> 422 `idempotency_key_reused`/`idempotency_conflict`; in-flight -> 409 with `Retry-After`.
- `duplicate_content` 409 is separate from idempotency: inspect `details.existingPostId` only when present; do not treat as automatic dedupe guarantee.
- `externalId` is proposed as opaque intent ID for correlation after schema support, not a dedupe guarantee.

## 9. Fixtures

All fixtures are sanitized, no real secrets, URLs use `.invalid` or `media.zernio.com` placeholders, and keys use `sk_test_...` placeholders. Located in `tests/fixtures/zernio/`:

- `publish-payload.json`
- `profiles-list.json`
- `connection-awaiting.json`, `connection-connected.json`, `connection-expired.json`
- `accounts-list-page1.json`, `accounts-list-page2.json`
- `publishing-limits.json`
- `media-upload-create.json`, `media-upload-complete.json`
- `post-validation-ok.json`, `post-validation-failed.json`
- `post-create-202.json`, `post-published.json`
- `job-status.json`
- `error-timeout.json`, `error-zernio-4xx.json`

## 10. File ownership for Z2/Z3 (from Z0 audit, binding)

Z1 writer (this stage) owns only: `docs/architecture/zernio-tiktok-contract-v1.md`, `docs/architecture/publishing-adapters.md`, `tests/fixtures/zernio/**`. Z1 must not edit `docs/architecture/zernio-z0-audit.md`, application code, migrations, `pyproject.toml`, `uv.lock`, existing tests, or routes.

| Path | Writer | Boundary |
|---|---|---|
| `packages/persistence/src/ve_persistence/schema.py`, `migrations/versions/0046_*.py` (new) | A | provider/binding/config/attempt schema; never edit 0045 |
| `services/orchestrator/src/ve_orchestrator/app_settings.py` | A | managed keys/defaults |
| `services/orchestrator/src/ve_orchestrator/tiktok_accounts.py`, `credentials.py`, `vault.py` | A | native disable, Zernio binding, write-only key |
| `services/api/src/ve_api/{managed,oauth,publishing_accounts,app}.py` | A | owner API, router registration, OAuth boundary |
| `packages/shared/src/ve_shared/logging.py` | A | redaction rules |
| `services/orchestrator/src/ve_orchestrator/zernio.py`, `zernio_transfer.py` (new) | B | thin SDK adapter and HTTPX transfer |
| `services/orchestrator/pyproject.toml`, `uv.lock` | B | SDK pin 1.6.483 only |
| `tests/unit/test_zernio_adapter.py`, `tests/integration/test_zernio_transport.py` (new) | B | fake/transport tests |
| `tests/integration/test_tiktok_zernio_data.py` (new) | A | migration/provider/native refusal/vault tests |
| Existing `tests/integration/test_tiktok_publishing.py`, `test_publishing.py`, `test_publication_gate.py`, `test_publication_metadata.py`, `tests/unit/*` existing | Z4/Z5 or unchanged | frozen in Z2/Z3 wave |
| `video_protection.py`, `tiktok_export.py`, `publication.py`, `tiktok_publishing.py`, `tiktok_routes.py` | Z4/Z5 later | frozen in Z2/Z3 |
| Dashboard views (`apps/dashboard/**`) | Z6 later | frozen in Z2/Z3 |
| `docs/architecture/zernio-z0-audit.md` | nobody | frozen |

A=Z2, B=Z3. Neither edits the other's files, and neither edits Z4/Z5/Z6 frozen paths.

## 11. Addendum (2026-12-31)

Fixed decision 5 proposed a managed key `publish.tiktok.zernio.enabled=false` for automatic sending. On 2026-12-31 we removed that option: the key is not a managed setting and does not exist in the server. Automatic Zernio sending is enabled whenever the global publishing gate (`VE_PUBLISHING_ENABLED`) allows publishing, the Zernio API key is stored, and the destination has a valid Zernio binding and connection. Native TikTok stays `DISABLED_BY_OWNER`. Everything else in this contract remains unchanged.
