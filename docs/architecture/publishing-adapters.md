# Publishing Adapters

- Status: Proposed design. No adapter is built.
- Decisions: [MVP Publishing Destinations](../decisions/mvp-publishing-destinations.md), [MVP Managed Configuration](../decisions/mvp-managed-configuration.md)
- Today: an approval and a handoff are recorded ([QC and approval](qc-and-approval.md)); nothing is sent to a platform.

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

## How an adapter fits

- **Where it runs:** in the control plane, as the managed-configuration decision says. A worker never holds a platform credential.
- **Input:** an approved handoff (`publication` row), the artifact bytes from Artifact Storage, and the destination with its stored credential (`credentials.read`).
- **State:** `publication` is immutable and only says that a handoff happened. The progress of the upload needs its own table (one row per attempt: destination, state, platform object ID, error code, timestamps), written with audit events like every other state change.
- **Idempotence:** one upload per artifact and destination. An attempt records the platform's object ID before it is treated as done, so a retry after a crash looks the video up instead of uploading twice.
- **Failure:** a refused credential marks the destination's readiness as expired or rejected (the state the dashboard does not have yet) and puts the publication on hold; a platform limit waits and retries within a bound; anything else is a stable error code.
- **Approval:** the adapter only acts on a `publication` row, which the database refuses without a governing approval. It never publishes on its own.
- **Interface:** one small contract per platform, for example `upload(video, metadata, credential) -> remote ID` and `status(remote ID)`, with a fake implementation for tests.

## Before the first adapter

1. Register an app and an account for one platform, and read its current terms.
2. Decide the title, description, and tags source: the handoff carries a title; descriptions and hashtags are not in the contract yet.
3. Start with YouTube: its limits are the clearest and it needs no public URL.
