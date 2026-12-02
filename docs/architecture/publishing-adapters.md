# Publishing Adapters

- Status: The YouTube adapter is built and has never run against YouTube. Instagram and TikTok are a design only.
- Decisions: [MVP Publishing Destinations](../decisions/mvp-publishing-destinations.md), [MVP Managed Configuration](../decisions/mvp-managed-configuration.md)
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
- **Instagram needs a public URL.** The engine serves nothing publicly (no public WAN ports, [LAN ingress](../decisions/mvp-lan-ingress.md)). Use the resumable upload session, or a decision on a public staging address.
- **TikTok audit.** Until our app is audited, every post is private. The criteria are not spelled out, and the docs say a client must not be for internal or private use only, which may exclude us.

## What is built for YouTube

An approved handoff to a YouTube destination is uploaded by a loop in the Orchestrator, every 10 seconds. It is inert until the owner has entered the Google OAuth client and connected the destination.

- **Connection.** Pengaturan, "Kredensial layanan": enter the Google OAuth client ID and secret. Then press "Sambungkan" on a YouTube destination. The browser goes to Google, the owner picks the channel, and the refresh token goes straight into the vault as the destination's credential. The flow uses a state value and PKCE, is single use, and expires after 10 minutes. It must start from the public address, because Google accepts only a public return address (`<public origin>/api/v1/owner/oauth/callback`); register that address in the Google Cloud console. Scope: `youtube.upload`.
- **Upload.** Refresh the access token, start a resumable session with the title (cut to 100 characters), the privacy, and the category, then send the bytes in one request. The privacy defaults to `private` and the category to 27 (Education); both are set in Pengaturan, group "Publikasi". Description and tags are not in the handoff yet, so the description is empty.
- **State.** One `publication_attempt` row per handoff: `UPLOADING`, `RETRY_WAIT`, `PUBLISHED`, or `FAILED`, with the YouTube video ID and link, or a stable error code. Every change is audited. The review screen shows it.
- **Retries.** A failure before the video leaves (network, platform error, quota) waits 1 minute, doubling to at most 1 hour, for up to 5 tries. A failure while the bytes are on the way (`publish.upload_interrupted`) is never retried by itself: YouTube may have kept the video, and a second upload would publish it twice. The owner checks the channel, then presses "Ulangi upload" with a reason. An upload that never reported back for 6 hours is taken as lost the same way. The wait, the limit, and the 6 hours are defaults, not confirmed by measurement.
- **A refused credential** (`credential.rejected`) marks the destination "Kredensial ditolak platform" until a new value is stored, and no approval is accepted for it meanwhile.
- **Failure notification.** A final failure writes a notification (`publication.failed`) to the same senders as a HOLD.

Not yet done: a resumable upload that continues after an interruption, a description and tags, YouTube Shorts-specific metadata, and a check against the real API. Before the first real upload, do one test with a private video and read the channel afterwards.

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

The YouTube table below is **not agreed yet**. It is what #134 built, and it was chosen without asking; it is to be replaced by the owner's answer.

| Field | Sent now | Source now |
|---|---|---|
| `snippet.title` | yes, cut to 100 characters | the handoff title, else the workflow name |
| `snippet.description` | empty | none |
| `snippet.categoryId` | yes | dashboard setting, default 27 |
| `status.privacyStatus` | yes | dashboard setting, default `private` |
| `status.selfDeclaredMadeForKids` | always `false` | fixed in code |
| tags, languages, `status.publishAt`, license, embeddable, thumbnail | no | none |

## Before the first real upload

1. In Google Cloud, create a project, enable the YouTube Data API v3, and create an OAuth client of type "web application" with the return address above. While the app is in testing mode, add the Google account as a test user; refresh tokens of an app in testing mode expire after a week (confirm in the console).
2. Enter the client ID and secret in the dashboard and connect each destination.
3. Upload one private video and read the channel afterwards. Only then trust the adapter.
4. Decide where the description and tags come from: the handoff carries a title; descriptions and hashtags are not in the contract yet.

Instagram and TikTok need their own app, account, and review first, as the table above shows.
