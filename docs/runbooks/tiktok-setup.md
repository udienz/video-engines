# Set up TikTok publishing

For the owner, once. Design: [Publishing Adapters](../architecture/publishing-adapters.md). The portal steps follow TikTok API for Business documentation read on 2026-12-29 (Organic, Accounts API v1.3) and the integration roadmap. No live portal session, app review, or live upload has been run: the adapter is tested against local fakes only.

Never put the app secret or a token in a chat, an issue, or a file in this repository. It is typed into the dashboard only.

## 1. The TikTok account

1. Use a TikTok account you own and can log in to, with access to post.
2. Decide which brands share it. One account can serve both destinations (`tiktok-science` for Science and `tiktok-general` for Storytelling) or each destination can have its own account; the code supports both. A changed account identity (`open_id`) stops old approvals from sending.
3. Do not store the account password anywhere in the engine.

## 2. The TikTok app and portal prerequisites

At the [TikTok API for Business portal](https://business-api.tiktok.com/portal/):

1. Register as a developer, then create an app under **Organic API > Accounts**. Do not use the advertising SDK, an advertiser token, or `open.tiktokapis.com/v2`.
2. Submit the **Accounts API Access Application Form** and request the minimum permissions needed for identity, account settings, video publishing, and publish status. Confirm the permission names in the portal permission matrix: `video.publish` for public posts, and `video.upload` if draft posts are needed. The app must pass review before live publishing calls work; review status is not checked by the engine.
3. Register the HTTPS return address for each deployment. It is the same owner callback as Instagram:

   | Deployment | Redirect URI |
   |---|---|
   | Production | `https://video-engine.udienz.web.id/api/v1/owner/oauth/callback` |
   | PREPROD (Visual Lab) | `https://video-engine-preprod.udienz.web.id/api/v1/owner/oauth/callback` |

   Use separate app credentials for PREPROD and production.
4. Prepare the media origin. TikTok fetches the MP4 from an HTTPS origin we own at `/tiktok-media/{opaque_token}.mp4`. The host must reach the engine's media route directly, without a login page, redirect, or bot challenge, and the proxy must not log full request URLs or cache responses. Verify ownership of the host or URL prefix in TikTok's URL property tool. The origin is a bare `https://host` value with no path, query, fragment, or credentials (at most 253 characters). No origin value has been supplied yet.

## 3. Non-secret configuration

The settings live in the database and are edited under **Pengaturan > Publikasi**. No environment variable holds these values. An example of the effective non-secret configuration:

```text
publish.tiktok.enabled = false
publish.tiktok.media_origin =
publish.tiktok.media_ttl_minutes = 90
```

| Key | Default | Meaning |
|---|---|---|
| `publish.tiktok.enabled` | `false` | Allow new TikTok POST calls. Off still allows read-only status checks. Set to `true` after the account, destination, and media origin are ready. |
| `publish.tiktok.media_origin` | empty | Owned HTTPS origin for short-lived grants. Empty keeps TikTok targets not ready. |
| `publish.tiktok.media_ttl_minutes` | `90` | Grant lifetime, 30 to 1440 minutes. 30 is our operational floor, not a TikTok limit. |

The secrets `tiktok.app_id` and `tiktok.app_secret` are write-only. Enter them under **Pengaturan > Publikasi**; no API response or log returns them.

## 4. Connect and enable

1. In **Pengaturan > Publikasi**, enter the TikTok app ID and app secret.
2. Under **Akun publikasi bersama > Tambah akun**, add a TikTok account such as `tiktok-main`, then press **Sambungkan** and complete the TikTok authorization page. Connecting never publishes and never enables sending.
3. Press **Periksa** to read the account. The server reads the token identity and `/business/video/settings/`, records whether public and draft posts are allowed, the account's maximum video duration, and which interactions (comment, Duet, Stitch) the account disables. Expiry comes from the token response; an expired token is refreshed once under a per-account lock.
4. Under **Tujuan publikasi > Tambah tujuan**, add `tiktok-science` (brand `science`) and `tiktok-general` (brand `storytelling`), choose the shared account under **Akun publikasi**, and enable each destination. A destination is ready only when the account is verified, not expired, not rejected, and the media origin is configured.
5. Confirm the media route from outside: a granted link answers GET and HEAD with `video/mp4`, `Accept-Ranges: bytes`, `Cache-Control: no-store`, 206 for a valid Range, and 416 for an invalid Range; an unknown, expired, or revoked token answers 404 `tiktok.media_not_found`. A login redirect or HTML page on this path means the proxy intercepts it.
6. Only then set `publish.tiktok.enabled` to `true`. Approve one short protected video for one destination and verify the post, caption, cover, labels, and ID on TikTok.

If every chosen destination is not ready, a Studio profile or schedule refuses with `studio.destination_unavailable` and names the action. The owner can either fix the destination or continue without destinations when that choice is available.

## 5. Diagnosis: permissions and URLs

| Symptom or code | Likely cause | What to check and do |
|---|---|---|
| `tiktok.media_origin_missing`, destination not ready | `publish.tiktok.media_origin` is empty or rejected | Set a bare HTTPS origin. Do not include a path or trailing slash. Turn sending on only after the route works from the public internet. |
| TikTok fails to download `video_url`; `tiktok.unreadable` on a URL that works in a browser | Proxy login, redirect, challenge, wrong path, expired or revoked grant | Exempt `/tiktok-media/` from authentication and redirects. Keep `Content-Length` exact and support Range. Grants expire after the TTL and are revoked after definite failure. Expiry does not prove the POST failed: check status instead of making a new grant or POST. |
| `tiktok.permission_missing` in review, export, or dispatch | Account settings show public or draft not allowed; account disables comment, Duet, or Stitch and the owner explicitly asked to enable it | Request or broaden permissions in the portal and wait for review, then press **Periksa** or **Sambungkan ulang**. Public and draft are checked separately. Choose an allowed mode. Leave interactions the account disables switched off. |
| `credential.rejected`, or account marked **Kredensial ditolak platform** | Token expired, revoked, or refused; authorization broken | The engine tries one refresh. If refused, reconnect with **Sambungkan ulang** and use the same account. One notification is sent when authorization breaks and one when it recovers. |
| `publish.account_changed` (`UNCERTAIN` or blocked target) | Reconnect returned a different `open_id`, or the snapshot is bound to an old identity | Reconnect the intended account, check the identity, then approve or schedule again. An old snapshot never posts to a replacement account. |
| `publish.outcome_unknown` / `UNCERTAIN` | A POST answer was lost, or no usable share ID came back | Do not repeat the POST. Check the TikTok account for the post, then resolve with the real post ID or mark it not published if proven absent. |
| `publish.quota_exceeded` | Account reached the per-minute (6) or per-day (15) limit, shared across brands | Wait for the scheduled retry window. The quota is reserved before the single POST. |
| `publish.schedule_passed` | The approved time is more than 24 hours late | Approve a new time. The engine holds the upload and sends at the chosen time; `publish_at` is never sent to TikTok. |
| `tiktok.caption_too_long`, `tiktok.mention_limit`, `tiktok.thumbnail_offset_out_of_range` | Caption exceeds 2,200 UTF-16 units or 30 mentions, or the cover offset is outside the video | Edit the caption or cover in review. Required credits are never dropped. |
| `tiktok.resolution_too_small`, `tiktok.fps_out_of_range`, `tiktok.file_too_large`, `tiktok.duration_too_short`, `tiktok.duration_exceeded`, `tiktok.audio_missing` | The file is outside 360 px minimum side, 23 to 60 fps, 1 GB, or 3 seconds to `min(600, account max)` | Replace the master or use another output. Long videos are not blocked at 180 seconds; the account's real cap applies after a check. |
| `tiktok.mode_missing`, `tiktok.disclosure_missing` | A TikTok approval lacks public or draft mode, or an explicit AI-generated value | Complete the TikTok plan in review and submit a fresh preview. Old approval requests without these fields are refused for TikTok. |
| `publish.platform_refused`, `publish.invalid_request`, `publish.forbidden` | TikTok refused the business call or the account cannot perform it | Read the stable code and message. Fix permissions, disclosure, or metadata; do not resend blindly. A definite refusal proven not published may retry within the 3-attempt, 1/5/15-minute bound. |

Manual export is the fallback while portal review or the media origin is pending: **Platform lain > Siapkan TikTok** downloads the authenticated MP4, copies the caption, and shows the label checklist. A download never becomes `PUBLISHED`; while a manual export awaits confirmation it blocks automatic dispatch for that account and video, and after confirmation it blocks API resend.

## 6. Upgrade and rollback

**Upgrade.** Migration `0045` follows `0044`. It is additive: existing Instagram accounts, credentials, and destinations are unchanged, and TikTok has no sending history until you use it. The deploy creates the TikTok tables and the `publish.tiktok.*` defaults; `publish.tiktok.enabled` starts `false`, so nothing posts on upgrade. YouTube and Instagram keep working. After the deploy, configure the origin, app credentials, account, and destinations as above, then enable sending.

**Rollback.** Turn `publish.tiktok.enabled` off first: new TikTok POSTs stop while read-only status reconciliation continues, and other platforms are not touched. Do not turn off global `VE_PUBLISHING_ENABLED` unless all publishing must stop. Keep migration `0045` and the stored records; a downgrade to `0044` is refused with `RuntimeError: TikTok publishing data exists; downgrade 0045 would lose active accounts, targets, attempts, grants, or exports` whenever any TikTok data exists. Removing that data is destructive and requires an explicit owner decision. An expired media grant does not prove a POST failed; leave an uncertain task for reconciliation. Removing a post already on TikTok is a separate owner action; the engine never deletes it.

**Evidence.** Local tests cover the contract with fake transports, migration upgrade and downgrade refusal, media rules, crash safety, quotas, and the media route. Live portal setup, URL retrieval by TikTok, and a real post remain to be done with the owner's approval and a test account.
