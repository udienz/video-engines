# MVP Instagram Reels Publishing

- Status: Accepted, built, and run against Meta; live acceptance passed on 2026-12-28 and the release is in production since 2026-12-28
- Decision date: 2026-12-28
- Scope: How approved videos, new and already published, reach Instagram Reels
- Amends: [MVP Publishing Destinations](mvp-publishing-destinations.md)
- How it works: [Publishing Adapters](../architecture/publishing-adapters.md#what-is-built-for-instagram-reels)

## Context

One Instagram account serves the Science and Storytelling brands, while their YouTube channels stay separate. The engine exposes nothing publicly, and finality closed a published video to every new approval.

## Decision

1. **Automatic means one approval.** The owner approves once for all targets; the system then uploads and retries by itself. No public publication happens without that approval.
2. **Facebook Login for Business with resumable upload.** The Instagram account is linked to a Facebook Page and a business portfolio. The bytes normally go straight to Meta. Meta's direct upload currently fails on Reels longer than about 50 seconds and leaves a container whose `video_status` reports an upload error while its top-level status still says `IN_PROGRESS`; after that failure (or a processing timeout) the next attempt gives Meta a short-lived signed link (`video_url`) to the same approved artifact served by the API public ingress. The link is minted with `VE_CREDENTIAL_KEY`, expires after one hour, opens only one promoted artifact, and exposes nothing else.
3. **A shared account.** The login belongs to an account that several destinations use. There is still one destination per platform and brand, and a new account needs no code change.
4. **Published videos.** The owner may ask for a protected copy of a published master (a re-encode, not a new render). The copy gets its own check and approval. The master does not change and nothing is backfilled by itself.
5. **Finality is narrowed.** A final video still refuses revisions and new content. The published file, or a protected copy of its master, may be approved and handed off to a platform other than YouTube.
6. **Fields.** Sent: `caption` (description, required credits, channel links, hashtags when there is room), `share_to_feed` (on by default, a destination setting), `thumb_offset` (a destination default, changeable per video), and `is_ai_generated` (from `contains_synthetic_media`). Not sent: `cover_url`, `collaborators`, `user_tags`, `location_id`, `audio_name`, `trial_params`. A chosen time is kept by the engine. Language, licence, category, playlist, and made-for-kids are not sent.
7. **Targets.** A profile, schedule, or request may name several destinations. The approval screen shows them.

## Consequences

- Live acceptance against Meta is required before Instagram is used: the permissions, the login dialog, the account lookup, the upload, and how Meta treats the files we render.
- Live acceptance passed on 2026-12-28 in the Visual Lab: a protected Reel (media `17943905955124631`, <https://www.instagram.com/reel/Dhfoqk1yGCi/>) published publicly to `@armunara`. Production connected the same shared account and enabled the Science and Storytelling Instagram destinations the same day.
- A live test is public. Meta documents no private or draft publication.
- Deleting a post is manual.
