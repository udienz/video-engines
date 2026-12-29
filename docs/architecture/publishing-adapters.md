# Publishing Adapters

- Status: The YouTube adapter is built and has run against YouTube: the development database (read on 2026-12-08) holds three `PUBLISHED` uploads to the `youtube-science` destination (2026-12-02, 2026-12-07, 2026-12-08), each approved by the owner's account: `PH-UJI-001` 1.0 (2026-12-02) and `PH-LIGHT-001-001` 1.2 (2026-12-07) are private on YouTube, and `PH-FRACTAL-004-001` 1.5 (2026-12-08) is public (its watch page opened without a login). Matched through the intake record of each approval on 2026-12-08. Resumable continuation, Shorts metadata, and the thumbnail path are not shown by that evidence. The Instagram Reels adapter is built, has run against Meta, and is in production since 2026-12-28 (release `d13-e0b358a`): a protected Reel published publicly from the Visual Lab to `@armunara` on 2026-12-28 (media `17943905955124631`, <https://www.instagram.com/reel/Dhfoqk1yGCi/>), and production has the same shared account connected with the Science and Storytelling Instagram destinations ready. TikTok is a design only.
- Decisions: [MVP Publishing Destinations](../decisions/mvp-publishing-destinations.md), [MVP Managed Configuration](../decisions/mvp-managed-configuration.md), [MVP Instagram Reels Publishing](../decisions/mvp-instagram-reels.md)
- Code: [`ve_orchestrator.publishing`](../../services/orchestrator/src/ve_orchestrator/publishing.py), [`ve_api.oauth`](../../services/api/src/ve_api/oauth.py)

This page records what each platform asks of an uploader, as read from its documentation on 2026-12-02, and how an adapter would fit the engine. Platform terms change often: read the linked page again before building each adapter, and treat the figures below as unconfirmed until then. We could not test any of this: it needs an app registered with each platform and an account of ours.

## What each platform asks

| | YouTube | Instagram Reels | TikTok |
|---|---|---|---|
| API | [YouTube Data API `videos.insert`](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert) | [Instagram Platform content publishing](https://developers.facebook.com/documentation/instagram-platform/content-publishing) | [Content Posting API, Direct Post](https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post) |
| Account | A Google account that owns the channel; two brand channels under one account match our setup | A professional account; the permissions are `instagram_business_basic` and `instagram_business_content_publish` | A TikTok account that authorizes the app |
| Delivery of the file | Resumable upload of the bytes | Meta fetches `video_url` from a public address at publish time, or a resumable upload session | Upload by chunks or by URL |
| Review | An audit is needed only for more quota than the default ([quota and compliance audits](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits)) | The app needs Standard or Advanced Access | An unaudited client posts only in private mode, for at most 5 users per day, to private accounts ([content sharing guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines)) |
| Limits found | 100 uploads per day in the Video Uploads quota; the docs disagree on how the quota is counted | 100 API posts per rolling 24 hours (a carousel section says 50); 300 MB; 3 seconds to 15 minutes; 23 to 60 fps | About 15 posts per day per creator |

Things that disagree or are unclear, to settle before building:

- **YouTube private lock.** Older pages say a video from a project created after 2020-07-28 is private until the project is audited. A newer revision-history entry says unverified projects are no longer restricted. Confirm with one test upload.
- **Instagram needs a public URL.** The engine serves nothing publicly (no public WAN ports, [LAN ingress](../decisions/mvp-lan-ingress.md)). Use the resumable upload session; if Meta's direct upload fails on a long video, a short-lived signed link through the existing public owner route is the fallback (see "What is built for Instagram Reels").
- **TikTok audit.** Until our app is audited, every post is private. The criteria are not spelled out, and the docs say a client must not be for internal or private use only, which may exclude us.

## What is built for YouTube

An approved handoff to a YouTube destination is uploaded by a loop in the Orchestrator, every 10 seconds. It is inert until the owner has entered the Google OAuth client and connected the destination.

- **Connection.** Pengaturan, tab "Publikasi": enter the Google OAuth client ID and secret. Then press "Kelola" and "Sambungkan" on a YouTube destination. The browser goes to Google, the owner picks the channel, and the refresh token goes straight into the vault as the destination's credential. The flow uses a state value and PKCE, is single use, and expires after 10 minutes. It must start from the public address (the `Origin` of the request must be `VE_OWNER_PUBLIC_ORIGIN`), because Google accepts only a public return address (`<public origin>/api/v1/owner/oauth/callback`); register that address in the Google Cloud console. A host behind a plain reverse proxy, without Cloudflare Access, qualifies. Scope: `youtube.upload`.
- **Upload.** Refresh the access token, start a resumable session with the fields in the table below, then send the bytes in one request. The privacy default is the dashboard setting `publish.youtube.privacy`, which we set to `public` on 2026-12-08 because every video has passed QC before approval (it was `private` before). The category to 27 (Education); both are set in Pengaturan, tab "Publikasi".
- **Thumbnail.** Set after the upload; a failure leaves the video published, sends its own notification, and can be tried again from QC & Approval ("Ulangi thumbnail"). A 403 is recorded as `publish.thumbnail_forbidden`; the usual cause reported for it is a channel without phone verification, which we have not confirmed.
- **Schedule.** The owner may pick a time per video on the handoff screen. The video is uploaded as private with `status.publishAt`, and YouTube publishes it at that time. If the time has passed when the upload starts, the upload fails with `publish.schedule_passed` instead of publishing early; a retry can bring a new time.
- **Thumbnail.** After a successful upload, a handoff that has a `thumbnail` asset gets its thumbnail set in a second step. A refusal soon after the upload (the video is still processing) is tried again after 2 minutes, doubling, up to 5 tries. A thumbnail that fails for good is reported, and the video stays published.
- **State.** One `publication_attempt` row per handoff: `UPLOADING`, `RETRY_WAIT`, `PUBLISHED`, `FAILED`, or `UNCERTAIN`, with the YouTube video ID and link, or a stable error code. Every change is audited. The review screen shows it.
- **Retries.** A failure before the video leaves (network, platform error, quota) waits 1 minute, doubling to at most 1 hour, for up to 5 tries. A failure while the bytes are on the way (`publish.upload_interrupted`) is never retried by itself: YouTube may have kept the video, and a second upload would publish it twice. The attempt becomes `UNCERTAIN`; the owner checks the channel and records "not there" (then "Ulangi upload" is offered) or "there" with the video ID, which records the upload as published ([Video Finality](video-finality.md#uncertain-uploads)). An upload that never reported back for 6 hours is taken as lost the same way. The wait, the limit, and the 6 hours are defaults, not confirmed by measurement.
- **A refused credential** (`credential.rejected`) marks the destination "Kredensial ditolak platform" until a new value is stored, and no approval is accepted for it meanwhile.
- **Failure notification.** A final failure writes a notification (`publication.failed`) to the same senders as a HOLD.

Not yet done: a resumable upload that continues after an interruption, YouTube Shorts-specific metadata, and a check against the real API. Before the first real upload, do one test with a private video and read the channel afterwards.

## What is built for Instagram Reels

Code: [`instagram`](../../services/orchestrator/src/ve_orchestrator/instagram.py) (calls and caption), [`staged`](../../services/orchestrator/src/ve_orchestrator/staged.py) (state machine), [`publishing_accounts`](../../services/orchestrator/src/ve_orchestrator/publishing_accounts.py). Migration `0044`. Live acceptance ran against Meta on 2026-12-28 and the release is in production since the same day.

- **Account.** Settings, Publishing: enter the Meta app ID, app secret, and the Facebook Login for Business configuration ID; add a publishing account; press "Sambungkan". The code is exchanged for a token and then for the long-lived one, about 60 days; the dashboard shows the expiry. A system user token may never expire, and then there is no date. Seven days before it, and again when it has ended or Meta refused it, one notification asks the owner to connect again; an ended token makes the account's destinations not ready. Setup: [Instagram setup](../runbooks/instagram-setup.md). Meta documents no PKCE for this login, so the single-use state value and the app secret protect it. When the login reaches several Instagram accounts the owner picks one. Instagram destinations point to the account; a refused token stops all of them.
- **Upload.** Create a `REELS` container with `upload_type=resumable`, send the bytes to `rupload.facebook.com`, look at the container once a minute, then publish. It runs in its own loop, so Meta never delays YouTube. The status call also asks for `video_status` and treats an error in its upload or processing phase as a dead container, even when the top-level status still says `IN_PROGRESS` or `FINISHED`. A container that is still not ready after 15 minutes is given up for a new one.
- **Fetch fallback.** When a direct upload fails with `publish.processing_failed` or a container times out, the next attempt creates the container with `video_url` instead: a signed link to the same approved artifact at `<public origin>/api/v1/owner/publishing/instagram/source/<token>.mp4`. The token is HMAC-signed with `VE_CREDENTIAL_KEY`, expires after one hour, and serves only a promoted artifact (`ve_shared.media_fetch`, `ve_api.public_media`). The orchestrator only uses it when `VE_OWNER_PUBLIC_ORIGIN` and the credential key are set; otherwise it retries the direct upload.
- **States.** `UPLOADING`, then `PROCESSING`, then `PUBLISHED`; or `RETRY_WAIT`, `FAILED`, `UNCERTAIN`.
- **Never twice.** Nothing is public until `publish_requested_at` is committed, so any earlier failure starts over with a new container. After it, publishing is asked again only when Meta clearly refused or the container is `EXPIRED`. Otherwise the post is searched for by caption and time on the account, and after 8 tries the owner decides (`UNCERTAIN`, resolved with the Reel code). Publishing one container twice is not documented, so it is never tried.
- **Schedule.** The engine holds the upload, prepares the container 15 minutes early, and publishes at the time. More than 24 hours late it fails with `publish.schedule_passed`.
- **Limits.** The posting limit is read from `content_publishing_limit` (the docs disagree on 50 or 100). A full limit waits.
- **Caption.** At most 2,200 characters and 30 hashtags. Credits and channel links are kept whole; a long description is shortened at a word with "…". The approval screen shows the caption.
- **Other platforms.** A published video offers its brand's other destinations in the inventory. The owner asks for a protected copy, reviews it, and approves it ([Video Finality](video-finality.md#other-platforms-after-finality)).

| Instagram field | Value |
|---|---|
| `caption` | description, credits, footer links, hashtags from the tags |
| `share_to_feed` | destination default, yes when unset |
| `thumb_offset` | the owner's edit, then destination default; left out when beyond the video's length |
| `is_ai_generated` | `contains_synthetic_media` |

**File rules.** Meta's specification asks for no edit lists, the index first, AAC at 128 kbps and at most 48 kHz stereo, H.264 or HEVC 4:2:0 with closed GOPs, 23 to 60 frames per second, at most 1920 pixels wide, 25 Mbps, 3 seconds to 15 minutes, and 300 MB. Our masters had edit lists and AAC near 317 kbps, so the [protected copy](media-protection.md#from-master-to-publication) of a brand with an Instagram destination is written to fit. Width, frame rate and duration are not changed; Meta refuses a file outside them and the upload fails.

Confirmed against Meta on 2026-12-28: the login dialog accepts `config_id` and `override_default_response_type` outside the JavaScript SDK; `instagram_business_account` is returned by `/me/accounts`; `business_management` was not needed. That configuration issued a system user token that never expires (no expiry is stored and no expiry notification applies), and the live acceptance published with it. Meta accepted a protected copy written by `media.protect`. A full upload answered HTTP 400 `ProcessingFailedError` while its container still reached `FINISHED`; the adapter treats that answer as pending and polls the container. A user token, a Page token, scheduled publishing, long-form 16:9 video, and resolving an `UNCERTAIN` publication have not been run live.

Confirmed against Meta on 2026-12-29: the direct upload endpoint now answers HTTP 400 `ProcessingFailedError` after about 32 seconds for every Reel longer than about 50 seconds (duration, size, encoding, and edit lists made no difference; a 60-second file that had published before failed on retry). The container's top-level `status_code` can stay `IN_PROGRESS` (or become `FINISHED`) while `video_status.uploading_phase.status` is `error` with `bytes_transferred=0` and code `1363008` (`FILE_NOT_FOUND`). Creating a container with `video_url` instead finished in about 40 seconds for a short clip and about 4 minutes 16 seconds for a 123-second Reel. While a new `video_url` container is preparing, the status call answers HTTP 400 subcode `2207065` ("video_status is not a valid parameter for the media type") until Meta resolves the media type; the adapter treats that subcode as not ready. Once a `video_url` container fails, the same call keeps answering `2207065`; asking for the plain `id,status,status_code` shows the `ERROR` status (for example `2207077`), so the adapter retries the plain fields on `2207065` and catches the failure instead of polling until the timeout. Polling four dead containers every 60 seconds hit the app rate limit `(#4)` and backed off six hours; the earlier phase-error detection and a 15-minute processing limit avoid that.

## How an adapter fits

- **Where it runs:** in the control plane, as the managed-configuration decision says. A worker never holds a platform credential.
- **Input:** an approved handoff (`publication` row), the artifact bytes from Artifact Storage, and the destination with its stored credential (`credentials.read`).
- **State:** `publication` is immutable and only says that a handoff happened. The progress of the upload is in `publication_attempt` (one row per handoff: state, platform object ID, error code, timestamps), written with audit events like every other state change.
- **Idempotence:** one upload per artifact and destination. An attempt records the platform's object ID before it is treated as done, so a retry after a crash looks the video up instead of uploading twice.
- **Failure:** a refused credential marks the destination's readiness as rejected and fails the upload; a platform limit waits and retries within a bound; anything else is a stable error code.
- **Approval:** the adapter only acts on a `publication` row, which the database refuses without a governing approval. It never publishes on its own.
- **Interface:** one small contract per platform, for example `upload(video, metadata, credential) -> remote ID` and `status(remote ID)`, with a fake implementation for tests.

## Fields: agreed with the owner, not chosen by us

The owner decides which fields an adapter sends. The list is drawn up and agreed before the code (see the rule in `CLAUDE.md`). A field that is not in an agreed table is not sent.

**YouTube, agreed on 2026-12-02** (issue #136). The first version (#134) sent only the title, privacy, and category, chosen without asking; this table replaces it. For each field, the first value found wins: the owner's edit at handoff, then the editorial handoff, then the destination's default. A field with no value anywhere is not sent, so YouTube applies its own default. The owner's approval stays required; the metadata fills in by itself and the owner edits it only if wanted.

| YouTube field | Value | Source |
|---|---|---|
| `snippet.title` | the handoff title (the workflow name if there is none), cut to 100 characters | handoff |
| `snippet.categoryId` | a number | edit, then handoff `category_id`, then destination default, then the dashboard setting (27) |
| `status.privacyStatus` | The dashboard setting `publish.youtube.privacy` (`public` since 2026-12-08), unless changed; always `private` when a time is scheduled, and always `private` for an automatic upload ([Automatic Private Handoff](automatic-private-handoff.md)), whatever the setting says | dashboard setting |
| `snippet.description` | text, followed by the footage credit block when the bundle holds stock pictures the engine fetched ([rules](../decisions/mvp-footage-service.md)) | edit, then handoff `description`; credits from the engine's own provenance |
| `snippet.tags` | list; over 500 characters in all (commas and quotes counted) the last tags are dropped | edit, then handoff `tags` |
| `snippet.defaultLanguage` | language code | handoff `language` only ([not editable](video-finality.md#language)) |
| `snippet.defaultAudioLanguage` | language code | handoff `audio_language` only |
| `status.license` | `standard` becomes `youtube`; `creative_commons` becomes `creativeCommon` | edit, then handoff `license`, then destination default |
| `status.embeddable` | yes or no | edit, then handoff `embeddable`, then destination default |
| `status.publicStatsViewable` | yes or no | edit, then handoff `public_stats_viewable`, then destination default |
| `status.containsSyntheticMedia` | yes or no | edit, then handoff `contains_synthetic_media`, then destination default |
| `status.selfDeclaredMadeForKids` | yes or no | destination default only (a statement about the audience, not part of the handoff) |
| `status.publishAt` | a time, sent as UTC | the owner, per video, at handoff |
| thumbnail (`thumbnails.set`) | the image | handoff asset with `role: thumbnail`; switched off by the edit or the destination default `thumbnail` |
| `localizations` | title and description in other languages, only with a `defaultLanguage` | handoff `localizations` |
| `notifySubscribers` (upload parameter) | `false` when switched off | edit, then destination default |
| playlist (`playlistItems.insert`) | playlist ID, added after the upload | edit, then destination default `playlist_id` |

**Added for issue #704.** The publisher appends the pinned description footer (official channels, owner text and links) under the description and its localizations ([Media Protection](media-protection.md#description-footer)).

**Added on 2026-12-26.** Category per video, translations, notification, playlist, and the thumbnail switch. The publisher also appends to the description, when they fit: chapters for a video of 3 minutes or more (from the render timeline and each scene's screen text; at least 3 chapters of 10 seconds) and up to 3 hashtags from the tags. A description that already has timestamps or a hashtag keeps only its own. The playlist is tried up to 5 times; a failure leaves the video published, shows on QC & Approval, and is audited as `publication.playlist_failed`.

**Studio thumbnail.** `studio_package.py` writes `package/thumbnail.jpg` without AI: the picture of `publish.thumbnail_scene` (else the first pictured scene), 1280×720 or 720×1280, at most 2 MB, with `publish.thumbnail_text` (else the title) drawn by FFmpeg. A thumbnail that cannot be made never holds the package. Whether YouTube shows a custom thumbnail on a Short is not verified.

Defaults are per destination only, edited in Pengaturan next to each destination. The time is entered in the browser's time zone and sent as UTC; it must be at least 15 minutes ahead (our default, not confirmed with YouTube). The language codes are passed as the handoff gives them (for example `id` or `id-ID`); whether YouTube accepts both forms is not verified.

**YouTube metadata change after the upload, agreed on 2026-12-09** (T8 of the video domain model plan). `POST /v1/owner/publications/{id}/metadata` sends these fields with `videos.update`, and only these:

| Our field | YouTube field | Note |
|---|---|---|
| `title` | `snippet.title` | up to 100 characters |
| `description` | `snippet.description` | the owner edits the whole text as shown; the footage credit block is not added again |
| `tags` | `snippet.tags` | up to 500 characters in all |
| `category_id` | `snippet.categoryId` | a number |
| `license` | `status.license` | `standard` or `creative_commons` |
| `embeddable` | `status.embeddable` | yes or no |
| `public_stats_viewable` | `status.publicStatsViewable` | yes or no |
| `contains_synthetic_media` | `status.containsSyntheticMedia` | yes or no |

**Not changed by this operation, so not sent as a change:** privacy, schedule, language (finality), thumbnail, captions, playlists, and made-for-kids. `videos.update` replaces every mutable field of a part that is left out, so the adapter reads the video with `videos.list` (`part=snippet,status`), sends back the mutable fields it read (`title`, `description`, `tags`, `categoryId`, `defaultLanguage`, `defaultAudioLanguage`; `privacyStatus`, `license`, `embeddable`, `publicStatsViewable`, `selfDeclaredMadeForKids`, `containsSyntheticMedia`, `publishAt`) with the owner's changes applied, and returns what YouTube holds afterwards. Read-only fields are not sent. One change costs 51 quota units (a read at 1, an update at 50); the dashboard reads the video once when the panel opens and does not poll.

**Scope.** `videos.list` and `videos.update` do not accept the `youtube.upload` scope. The login now asks for `youtube.upload` and `youtube` together. A destination connected before this change has a token without the second scope: the change fails with `publish.scope_insufficient` until the owner presses "Sambungkan" on the destination again. Uploads keep working meanwhile.

**Record.** Each request is a row in `publication_metadata_update` (changes, the fields before and after, the owner, the time, the state `PENDING`, `APPLIED`, or `FAILED`, and a stable error code), with audit events `publication.metadata_requested`, `publication.metadata_updated`, and `publication.metadata_failed`. The same idempotency key with the same changes is a replay that does not call YouTube again; with other changes it is a 409. A failed row is not retried by itself: a new key tries again. The artifact, the upload attempt, the Video, and its finality are not written.

**Not in the table, so not sent:** caption files, recording date and location, and any field not listed above. The Instagram table is [below](#what-is-built-for-instagram-reels). TikTok has no agreed table yet.

## Before the first real upload

1. In Google Cloud, create a project, enable the YouTube Data API v3, and create an OAuth client of type "web application" with the return address above. While the app is in testing mode, add the Google account as a test user; refresh tokens of an app in testing mode expire after a week (confirm in the console).
2. Enter the client ID and secret in the dashboard and connect each destination.
3. Upload one private video and read the channel afterwards. Only then trust the adapter.
4. Check the language codes YouTube accepts and that a scheduled upload shows the time you chose.

Instagram: a professional account linked to a Facebook Page and a business portfolio, a Meta app with Facebook Login for Business, the return address above registered in it, and a live test before real use (it is public): [Instagram setup](../runbooks/instagram-setup.md). TikTok needs its own app, account, and review first.
