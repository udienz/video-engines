# Owner Actions

Everything that only the owner can provide, in one list. Other work does not wait for these; each item says what it unblocks. Status date: 2026-12-06. Tick an item, with the date, in the issue named on its line, not here, so GitHub stays the single place that tracks work.

## A. Access and credentials

| # | Action | Unblocks | Where it goes |
|---|---|---|---|
| A1 | A Pixabay API key (a Pexels key too, when Pexels issues keys again) | The first real footage request ([#185](https://github.com/udienz/video-engines/issues/185), [#192](https://github.com/udienz/video-engines/issues/192)) | Dashboard, Pengaturan, write-only |
| A2 | A Google Cloud project with an OAuth client, the redirect `<public origin>/api/v1/owner/oauth/callback` registered, and a test channel; then press **Sambungkan** once | The first YouTube upload, private ([#133](https://github.com/udienz/video-engines/issues/133), [#169](https://github.com/udienz/video-engines/issues/169)) | Dashboard, Pengaturan, tab Publikasi |
| A3 | A Telegram bot token and the chat ID | The first HOLD notification ([#83](https://github.com/udienz/video-engines/issues/83)) | Secret file `ve_notify_telegram_bot_token` and `VE_NOTIFY_TELEGRAM_CHAT_ID`, or the dashboard |
| A4 | The engine host reachable from the editorial scheduler, and the submitter token from `make submitter` put in the scheduler's secret store | A package reaching the engine with no manual step ([#161](https://github.com/udienz/video-engines/issues/161), [#163](https://github.com/udienz/video-engines/issues/163)) | [Production Workflow and Intake](production-intake.md) |
| A5 | The authentik OIDC client, the owner's `sub`, and the second redirect for the LAN | Owner sign-in on the LAN and remote paths ([#44](https://github.com/udienz/video-engines/issues/44)) | [Owner Access](owner-access.md) |
| A6 | A GitHub token with the `workflow` scope, or the owner applies the patch from [#202](https://github.com/udienz/video-engines/issues/202) | Workflow hardening for the engine (SHA pins, permissions, timeouts) | The patch is complete; nothing else is needed |
| A7 | A professional Instagram account linked to a Facebook Page and a business portfolio; a Meta app with a Facebook Login for Business configuration (user access token; `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`) and the redirect `<public origin>/api/v1/owner/oauth/callback`. Enter the secrets in the dashboard only. Steps: [Instagram setup](instagram-setup.md) | The live acceptance test of Instagram Reels, which is public | Dashboard, Pengaturan, tab Publikasi |

## B. Infrastructure

| # | Action | Unblocks |
|---|---|---|
| B1 | The target server (Dell 5070) with Linux, Docker, and a user that may run Compose | Every host-bound item in the [acceptance checklist](../../INSTALL.md#mvp-acceptance-checklist) |
| B2 | The storage mount: a dedicated durable disk at a stable path for the MVP (a NAS only if you want one) | [#89](https://github.com/udienz/video-engines/issues/89), [Storage decision](../decisions/mvp-storage-evolution-and-retention.md) |
| B3 | Deployment access for the validation run (SSH or a session on the host) and permission to start the stack there | The first real run: [#47](https://github.com/udienz/video-engines/issues/47), [#163](https://github.com/udienz/video-engines/issues/163) |
| B4 | A window on the host for measurements: a render of at least five minutes with Piper timed apart, and the iGPU probe if wanted | [#49](https://github.com/udienz/video-engines/issues/49), [#36](https://github.com/udienz/video-engines/issues/36), [#175](https://github.com/udienz/video-engines/issues/175) |
| B5 | An off-site backup destination (rclone to Google Drive) and the Restic password kept outside the host | Restore from off-site ([#42](https://github.com/udienz/video-engines/issues/42)) |
| B6 | Required status checks in the engine's ruleset `HEAD` (it already blocks deletion and force push and requires a pull request, with no bypass actor), so a red CI stops a merge. Adding them also blocks Dependabot pull requests, whose commits skip CI. The private editorial and root repositories cannot have rulesets or protection on the free plan (the API answers 403) | Required checks; see [#202](https://github.com/udienz/video-engines/issues/202) and [Development](../development.md#keamanan-workflow) |
| B7 | The nginx snippet on the public host that forwards intake and asset upload | A cloud scheduler reaching intake ([Intake Reachable from Outside](../decisions/mvp-public-intake.md)) |

## C. Decisions

These are our defaults, not confirmed. Answer in the named record or issue; code does not change until you do, except where noted.

| # | Question | Our default | Record |
|---|---|---|---|
| C1 | Keep HyperFrames as an optional second renderer? | Built and off by default (`VE_RENDER_RENDERERS=remotion`). Its image build and a host measurement are pending, so we do not turn it on for production yet | [Render Bundle](../architecture/render-bundle.md), [#175](https://github.com/udienz/video-engines/issues/175) |
| C2 | Narration inside the render worker, or a worker of its own? | A task of its own, spoken once (we decided 2026-12-08) | [TTS decision](../decisions/mvp-narration-spoken-once.md), [#159](https://github.com/udienz/video-engines/issues/159) |
| C3 | Run RustFS? | Your stated preference: yes, later. The filesystem adapter on a dedicated disk now; the RustFS adapter only on a measured need, with no contract change | [Storage decision](../decisions/mvp-storage-evolution-and-retention.md) |
| C4 | Retention periods | Final videos kept; unchosen footage 30 days; failed outputs 14 days; Restic 7 daily, 4 weekly, 6 monthly. No code deletes anything until you confirm | [Storage decision](../decisions/mvp-storage-evolution-and-retention.md) |
| C5 | A metrics and alert stack | None; `/metrics`, logs, and Telegram HOLD only | [Observability](../decisions/mvp-observability.md) |
| C6 | Backup schedule and the data loss you accept between backups | Daily at 02:00 Jakarta | [Backup](../../infrastructure/backup/README.md) |
| C7 | TikTok adapter: the field list | Not started; needs your answers before code (Instagram is [decided](../decisions/mvp-instagram-reels.md)) | [Publishing Adapters](../architecture/publishing-adapters.md) |
