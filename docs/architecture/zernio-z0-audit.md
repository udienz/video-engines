# Z0 audit: TikTok via Zernio

Baseline: `origin/main` at `7291254dae3d1cd7c1190c41dfb5cd59470af509` (verified in
`/home/mahyuddin/work/ve-zernio-z0-a1`, branch `ve-zernio/z0-a1`).
Mandate: `VE-TIKTOK-ZERNIO-COORDINATOR.md` revision 5,
SHA-256 `f206c1b0a888d380f9ac66e9c227c15142a6df65b83214149e26b6dac997a92d`.
This is a code and coordination audit only. It does not review the native TikTok app, credentials,
test accounts, or native services; native `DISABLED_BY_OWNER` is not a blocker. No production data,
network calls to Zernio/TikTok, uploads, deployments, or schema changes were made.

## 1. Baseline and current-state evidence

- Engine head: `7291254dae3d1cd7c1190c41dfb5cd59470af509` (`Adopt ve-explainer 2.1.5-compact in
  the runner bundle (#721)`). Working tree is clean before this report.
- Latest migration: `0045_tiktok_publishing.py`; no migration was added after #712.
- Changes on `main` after #712 (`a8f0acf4`): #713 vision router, #714 Instagram transient fix,
  #716 ve-explainer default, #718 Instagram truncated Reels, #720 QC Instagram delivery size, #721
  ve-explainer bundle. #713 changed `services/api/src/ve_api/managed.py` and
  `services/orchestrator/src/ve_orchestrator/app_settings.py`; #714/#718 changed
  `docs/architecture/publishing-adapters.md`. There was no change to `tiktok_publishing.py`,
  `tiktok_export.py`, `tiktok_routes.py`, `video_protection.py`, or migrations.
- Open PRs at audit time (`gh pr list`): #703 (`uv-build` range), #702 (`typescript` 7.1.2), #701
  (`npm-minor-and-patch` group), #700 (`rustfs`). All are dependency/compose updates; the Python
  and npm lockfile PRs can conflict with Z3's SDK dependency edit and must be rebased or resolved
  by the branch owner.
- Open issues at audit time (`gh issue list`): #715 (`sculta` upgrade, media), #202 (workflow
  hardening/security owner action), #49 (benchmarks/worker). None overlaps the Z0 deliverable.
- Existing coordination/handoff state is in the coordinator ledger and other task locks; this
  report does not edit or copy those records.

## 2. End-to-end flow and ownership points

The table names one routing point and one duplicate/concurrency guard for each required path.
Existing native behavior must be preserved; the Zernio path needs the same guards, not a second
parallel writer.

| Path | Single routing point | Single duplicate guard |
|---|---|---|
| `GET /v1/owner/publication-plan` | `services/api/src/ve_api/video_protection.py:publication_plan` -> `_plan` -> `_tiktok_prepared` -> `tiktok_export.prepare` | `_plan`'s `handed` query excludes destinations already taken by a non-`FAILED` publication (including protected copies); DB invariant `publication(artifact_id, destination)` unique |
| `POST /v1/owner/publication-approvals` | `video_protection.py:approve_publication` -> `publication.decide` then `publication.hand_off` in one transaction | `publication.decide` `_lock` + `_published` conflict check; `publication.hand_off` returns the existing handoff instead of inserting twice (`approval.already_handed_off`) |
| Snapshot write | `services/orchestrator/src/ve_orchestrator/tiktok_export.py:write_snapshot`, called by `publication.hand_off` | Advisory transaction lock `pg_advisory_xact_lock(hashtextextended("tiktok-dedupe:{account_id}:{source_artifact_id}:{revision}", 0))` plus active `tiktok_snapshot.dedupe_key` lookup |
| Claim | `services/orchestrator/src/ve_orchestrator/tiktok_publishing.py:_claim_one` (through `run_pass`) | Transactional claim with 5-minute lease; `tiktok_attempt` unique `(publication_id, generation)`; `_reap` handles expired leases |
| Upload / media transfer | `services/api/src/ve_api/tiktok_routes.py` `GET/HEAD /tiktok-media/{token}.mp4` for the native grant; adapter `publish` call from `tiktok_publishing._send_one` | `_reserve_intent` validates `tiktok_attempt` under `FOR UPDATE`, generation `UPLOADING`, unexpired lease, and inserts/reuses only one grant per generation (unique `token_sha256`; prior grants revoked) |
| Publish intent | `tiktok_publishing._reserve_intent` (called once before the platform POST) | Row lock requires `gen.state == "UPLOADING"` and `gen.intent_at IS NULL`; then commits `intent_at` and audit `publication.publish_requested` before any network POST |
| Poll / status reconciliation | `tiktok_publishing._poll_one` -> `_apply_status` | `_apply_status` locks `tiktok_attempt` and ignores a late answer when state is not `PROCESSING` or `share_id` changed; terminal states never downgrade |
| Finality / post ID | `tiktok_publishing._apply_status` `PUBLISH_COMPLETE` branch | `_apply_status` checks existing `tiktok_post_id`/`publication_attempt.remote_id` ownership before accepting; DB unique `tiktok_post_id(account_remote_id, post_id)`, unique `(publication_id, post_id)`, partial unique primary and `publication_attempt.remote_id`, plus `remote_id_iff_published` check |
| Manual export | `services/api/src/ve_api/tiktok_routes.py` `/v1/owner/tiktok/manual-exports*` -> `tiktok_export.start/confirm/cancel/list/download` | `tiktok_export.manual_export_blocks` (active `AWAITING`/`CONFIRMED` blocks API snapshot) and `start_manual_export` active-publication query; confirmed export blocks API permanently. Note: this is application-level locking only; no DB unique constraint exists for simultaneous first starts (risk R4) |

Flow sequence verified:

`GET publication-plan` (`_plan`, `_tiktok_prepared`) -> `POST publication-approvals` (owner
authorization, preview hash and `snapshot_version` checks, `raise_blocking`) -> `decide` and
`hand_off` (approval, protection, finality, footer, `publication`, `tiktok_snapshot`, plan) ->
`run_pass` (`_reap`, `_poll_one`, `_claim_one`) -> media grant / adapter upload -> `_reserve_intent`
-> platform POST -> `_store_share` (`PROCESSING`) -> `_poll_one`/`_apply_status` -> `PUBLISHED`
with real post ID, or bounded retry/unknown resolution -> manual export remains a separate evidence
path and never creates a `PUBLISHED` row.

### File list (baseline, relevant)

- API routes: `services/api/src/ve_api/video_protection.py`,
  `services/api/src/ve_api/tiktok_routes.py`, `services/api/src/ve_api/oauth.py`,
  `services/api/src/ve_api/publishing_accounts.py`, `services/api/src/ve_api/managed.py`,
  `services/api/src/ve_api/publication_metadata.py`, `services/api/src/ve_api/app.py`.
- Orchestrator: `services/orchestrator/src/ve_orchestrator/publication.py`,
  `services/orchestrator/src/ve_orchestrator/tiktok_export.py`,
  `services/orchestrator/src/ve_orchestrator/tiktok_publishing.py`,
  `services/orchestrator/src/ve_orchestrator/tiktok.py`,
  `services/orchestrator/src/ve_orchestrator/tiktok_accounts.py`,
  `services/orchestrator/src/ve_orchestrator/destinations.py`,
  `services/orchestrator/src/ve_orchestrator/credentials.py`,
  `services/orchestrator/src/ve_orchestrator/vault.py`,
  `services/orchestrator/src/ve_orchestrator/app_settings.py`,
  `services/orchestrator/src/ve_orchestrator/loop.py`,
  `services/orchestrator/src/ve_orchestrator/publishing.py`,
  `services/orchestrator/src/ve_orchestrator/protection.py`.
- Persistence: `packages/persistence/src/ve_persistence/schema.py`,
  `packages/persistence/src/ve_persistence/migrations/versions/0045_tiktok_publishing.py`,
  earlier migrations `0043_media_protection.py` and `0044_instagram_publishing.py`.
- Shared/UI: `packages/shared/src/ve_shared/logging.py`,
  `apps/dashboard/src/ui/views/{TikTokPlans,PublicationTargets,PublishFields,PublicationMetadata,PublishingAccounts}.tsx`,
  `apps/dashboard/src/ui/views/publishPlan.ts`, `apps/dashboard/src/api/schema.d.ts`.
- Tests: `tests/integration/test_tiktok_publishing.py`,
  `tests/integration/test_publication_gate.py`, `tests/integration/test_publishing.py`,
  `tests/integration/test_publication_metadata.py`, `tests/unit/test_vault.py`,
  `tests/unit/test_owner_auth.py`.

## 3. Vault, API authorization, and log redaction

- **Vault** (`vault.py`, `credentials.py`): AES-256-GCM with a 32-byte base64url key from
  `ve_credential_key`; credential name is bound as AEAD associated data, so a value cannot be
  moved between names. `credentials.read` is server-side only; audit records names/actions, not
  values. `VaultUnavailableError`/`VaultOpenError` are explicit failure paths.
- **API authorization**: owner routes depend on `CurrentOwner` (`owner_auth.py`: OIDC/Cloudflare
  identity, short-lived server-side session, rate limits); mutating owner actions call
  `who.require_owner()` and ownership checks such as `_owned_artifact`. Service submitter tokens
  in `auth.py` are a separate bearer credential and grant nothing else. Public media access is
  only the hashed, expiring, revocable `tiktok_grant` route; no owner session is required there,
  but token hash, artifact hash, `PROMOTED` state, storage provider, and expiry are checked.
- **Log redaction** (`packages/shared/src/ve_shared/logging.py`): JSON/console formatters recursively
  redact secret-like keys (`password`, `secret`, `token`, `authorization`, `cookie`, `api_key`,
  `credential`, `dsn`, etc.); `_HideCallbackQuery` hides callback query strings and
  `/tiktok-media/` tokens; `httpx`/`httpcore` INFO logging is suppressed to WARNING. Zernio SDK
  and HTTPX errors must still be sanitized for URLs, headers, and query parameters before logging;
  existing redaction is not proof that vendor errors are safe.

## 4. Zernio readiness without native app or `media_origin`

Current code couples TikTok to native prerequisites in several places:

- `tiktok_export.prepare` defaults `require_origin=True` and adds `tiktok.media_origin_missing`
  when `tiktok_accounts.media_origin(conn)` is absent; approval calls `_tiktok_prepared` without
  a provider-aware bypass. `tiktok_publishing._validate_static` also checks the media origin and
  `_reserve_intent` fails with `tiktok.media_origin_missing`.
- Native OAuth uses `tiktok.app_id`/`tiktok.app_secret` from the vault in `oauth.py`; the
  managed settings expose only those native keys. Native token refresh/account checks live in
  `tiktok_accounts.py`.
- `destinations.require_ready` currently means enabled + credential/account ready; it has no
  provider discriminator. `publishing_destination.platform` is `tiktok`; `business_id`/remote ID
  semantics in existing snapshots must not be repurposed.

Zernio can stand independently: upload media through the Zernio SDK/HTTPX path, not the native
public media URL. Z2 must add an explicit provider discriminator and a Zernio readiness path that
does not read native app credentials or require `media_origin`; Z3 must keep native app/token code
out of the Zernio adapter. Native paths must continue to reject locally with a stable code such as
`tiktok.native_disabled` without touching the native vault or blocking valid destinations.

## 5. Conflicts and risks

1. **Provider ambiguity**: no explicit provider column/binding exists on destinations, accounts,
   snapshots, or attempts. Adding it without rewriting old rows is required (Z2); do not change the
   meaning of `business_id`.
2. **`media_origin` gate**: shared `prepare` and publishing validation currently block all TikTok
   work without a native media origin. Z4/Z5 need provider-aware validation; Z2/Z3 must not edit
   those orchestration files silently.
3. **Shared orchestration monolith**: `tiktok_publishing.py` mixes native token refresh, media
   origin, grant, claim, publish, and polling. Z5 owns its change; Z2/Z3 freeze it and expose
   provider-aware interfaces from their own modules.
4. **Manual-export race**: `start_manual_export` has no DB unique/exclusion constraint for two
   concurrent first starts (it locks existing rows only). Z2/Z5 should add the smallest constraint
   or serialization while preserving existing evidence rows.
5. **Recent shared-file churn**: `managed.py` and `app_settings.py` changed in #713; docs changed
   in #714/#718. Rebase before editing and keep one writer per file.
6. **Dependency PR overlap**: #701/#702/#703 touch manifests/lockfiles; Z3's SDK pin must resolve
   with those branches rather than adding a competing lock edit.
7. **Log leak surface**: Zernio SDK/HTTPX exceptions and OAuth authorization URLs are not covered
   by the current callback/media filter. Add canary tests before accepting adapter output.

## 6. Available tests (baseline)

- `tests/integration/test_tiktok_publishing.py`: `test_a_public_post_is_sent_once_and_published_with_its_real_post_id`,
  lost-answer/unknown resolution, crash before/after intent, claim concurrency/refresh, changed
  `open_id`, revoked credential recovery, quota wait, validation, media range/expiry/revocation,
  manual-export blocking, migration 0044->0045 and downgrade refusal, owner preview/approval and
  stale-plan refusal.
- `tests/integration/test_publication_gate.py`: QC gate, approval/handoff invariants, DB refusal
  without governing approval, immutability, only gate module writes decisions/handoffs, disabled
  deployment, unsupported uploader.
- `tests/integration/test_publishing.py`: upload once, credential secrecy in audit/attempt,
  failure/retry/idempotency, owner login/session/CSRF, schedule validation, retry and metadata.
- `tests/integration/test_publication_metadata.py`: metadata update validation, replay/conflict,
  owner/CSRF enforcement, no credential path.
- `tests/unit/test_vault.py`, `tests/unit/test_owner_auth.py`: AEAD/key binding and OIDC/session
  verification. No existing Zernio adapter or `media_origin`-free TikTok test exists.

## 7. File-level ownership map for the Z2/Z3 wave (no overlap)

**Rule: one writer per aggregate/shared-write file.** A = Z2 (data, settings, credentials, API
owner contract). B = Z3 (SDK adapter, HTTPX transfer, account-check read path). Z4/Z5/Z6 files are
frozen for this wave.

| File / path | Writer | Allowed work / boundary |
|---|---|---|
| `packages/persistence/src/ve_persistence/schema.py` | **A only** | Provider/binding/config/oauth transaction/attempt fields and constraints |
| `packages/persistence/src/ve_persistence/migrations/versions/0046_*.py` (new) | **A only** | Compile/test on isolated empty DB and native fixture; never edit 0045 |
| `0045_tiktok_publishing.py` | **No editor** | Frozen; downgrade/upgrade coverage remains A's test scope |
| `services/orchestrator/src/ve_orchestrator/app_settings.py` | **A only** | Managed keys, defaults, validation; rebase past #713 |
| `services/orchestrator/src/ve_orchestrator/tiktok_accounts.py` | **A only** | Native disable/readiness separation and Zernio account binding helpers; no SDK calls |
| `services/orchestrator/src/ve_orchestrator/credentials.py`, `vault.py` | **A only** | Write-only Zernio key reference and vault tests; no plaintext readback |
| `services/api/src/ve_api/managed.py` | **A only** | Owner settings API, readback status/audit; no external call on save/open |
| `services/api/src/ve_api/oauth.py` | **A only** | Native local refusal and Zernio OAuth transaction/callback integration later; B does not edit |
| `services/api/src/ve_api/publishing_accounts.py` | **A only** | Account listing/check boundary and provider readiness; B supplies pure adapter callable |
| `services/api/src/ve_api/app.py` | **A only** | Sole router registration point; B must not edit |
| `packages/shared/src/ve_shared/logging.py` | **A only** | Redaction rules/tests; B reports leaks to A rather than editing |
| `services/orchestrator/src/ve_orchestrator/zernio.py` (new) | **B only** | Thin SDK adapter; no route/schema changes |
| `services/orchestrator/src/ve_orchestrator/zernio_transfer.py` (new) | **B only** | HTTPX streaming/validation/error sanitization; no route/schema changes |
| `pyproject.toml`, `uv.lock` (SDK pin) | **B only** | Lock SDK/dependencies; resolve with open PRs #701/#702/#703 |
| `tests/unit/test_zernio_adapter.py` (new) | **B only** | Fake SDK unit tests, constructor `max_retries=0`, error/timeout/pagination fixtures |
| `tests/integration/test_zernio_transport.py` (new) | **B only** | Real installed SDK with mocked HTTP transport; canaries for URL/key/secret leaks |
| `tests/integration/test_tiktok_zernio_data.py` (new) | **A only** | Migration, provider separation, native refusal, vault write-only, owner CSRF/readback |
| Existing `tests/integration/test_tiktok_publishing.py`, `test_publishing.py`, `test_publication_gate.py` | **Z5/Z4 only** | Frozen in this wave; A/B add new files above |
| `services/api/src/ve_api/video_protection.py`, `tiktok_export.py`, `publication.py`, `tiktok_publishing.py`, `tiktok_routes.py` | **Z4/Z5 later** | Frozen in Z2/Z3; provider hooks are specified by A/B interface handoff, not edited here |
| Dashboard views listed in section 2 | **Z6 later** | Frozen in this wave |

### Single-writer decision for shared write points

- **Schema/migrations and persisted aggregates**: A.
- **Router registration** (`app.py`) and managed API surfaces: A.
- **Orchestrator loop registration** (`loop.py`): reserve for Z5; neither A nor B edits it.
- **Shared tests and fixtures** (`test_tiktok_publishing.py`, `test_publishing.py`,
  `test_publication_gate.py`, existing fixtures/`conftest.py`): reserve for Z5/Z4; A and B use
  their own new test files.
- **Dependency lockfiles**: B, after rebasing with dependency PRs.
- **Logging shared module**: A.

## 8. Recommended Z2/Z3 split (no overlap)

- **Z2 (A)**: implement explicit provider markers and old-data inactive behavior; minimal
  migration/constraints for provider, profile/account binding, temporary owner-bound OAuth
  transaction, write-only vault reference, upload progress/intent/reconciliation; managed owner
  API and CSRF/role enforcement; local native-disabled response for all native actions; no native
  vault read/alerts; vault/log/audit tests and isolated migration tests. No SDK calls, no upload,
  no auto-enable.
- **Z3 (B)**: pin SDK and implement the thin adapter plus HTTPX transfer, validation, status/read
  functions for “check connection” with a fake credential provider; unit and transport tests for
  empty lists, pagination, similar names, changed IDs, disconnected account, 401/403/402/429/503,
  timeout, malformed responses, no fallback env credentials, URL/key redaction. B does not wire
  routes or schema; Z3.1 backend routes are integrated only after Z2 and Z3 acceptance, with A as
  single writer of `app.py` and route modules.

## 9. Acceptance and limitations

This audit satisfies Z0 evidence requirements: baseline SHA, flow map, single routing and
duplicate guard per path, vault/auth/redaction review, Zernio readiness findings without native
app or `media_origin`, conflicts, available tests, file-level A/B owner map with one writer per
shared file, and a non-overlapping Z2/Z3 split. GitHub PR/issue state was read once at audit time;
it can change and must be rechecked before branch creation. No application behavior was changed or
tested live; this is implemented-code reading only, not Development, Host, or Production
validation.
