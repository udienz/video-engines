# Video Finality

- Status: Implemented (issue #252). Stage T3 of the video domain model plan in `udienz/claude-project` (`project/video-engines/README.md`; rencana aslinya diarsipkan di `artifacts/video-engines/plans/2026-12-09-video-domain-model.md`), following decisions DM10, DM11, and DM12 there.
- Code: [`ve_orchestrator.video_finality`](../../services/orchestrator/src/ve_orchestrator/video_finality.py), [`ve_orchestrator.publishing`](../../services/orchestrator/src/ve_orchestrator/publishing.py), migration `0008`

A video sent with intake v2 ([Editorial Intake](editorial-intake.md#videos-intake-request-v2)) is final once it is on its brand's YouTube channel. A final video is not produced, approved, or uploaded again (one exception [below](#other-platforms-after-finality)); a change needs a new video with a new `video_id`. Packages sent with v1 have no video and are not affected.

## When a video becomes final

In the transaction that records an upload as `PUBLISHED`, the engine sets `video.finalized_at`, `final_publication_id`, and `final_package_revision`, when:

- the package that was uploaded belongs to the video (`video_package`), and
- the destination's platform is YouTube.

An approval already requires the destination to serve the package's brand ([QC and Approval](qc-and-approval.md)), and there is one destination per platform and brand, so that destination is the brand's official YouTube channel (DM11). An upload to another platform does not make a video final.

The video row is locked (`SELECT ... FOR UPDATE`) first, so two uploads that finish at once make the video final once. A success that arrives later leaves the values as they are. The change is audited as `video.finalized`.

## What a final video refuses

| Step | Code returned | Database guard |
|---|---|---|
| Intake of another package revision | 409 `intake.video_final` | `ve.video_final` on `video_package` |
| Owner approval (`APPROVED`) | 409 `approval.video_final` | `ve.video_final` on `approval` (`APPROVED`, `AUTO_APPROVED`) |
| Handoff, by the owner or automatically | 409 `publication.video_final` | `ve.video_final` on `publication` |
| Changing finality or identity | | `ve.video_final`, `ve.video_identity_immutable` on `video` |

A rejection is still recorded. Intake, approval, and handoff check first and answer with the code; the triggers refuse the row even if some code path skips the check. Each check locks the video row, so a new revision and the upload that makes the video final never pass each other.

## Other platforms after finality

A final video takes one more kind of approval and handoff: the published file, or a protected copy of the same master, to a platform other than YouTube (Instagram and TikTok; [Publishing Adapters](publishing-adapters.md)). This lets a second platform approved together with YouTube finish, and lets an already published video reach Instagram or TikTok. Other bytes, another revision, and YouTube stay refused; the database guard applies the same rule (migration `0044`, extended to TikTok in `0045`). A published master can be protected again only when the owner asks ([Media Protection](media-protection.md#publication-plan-and-one-approval)). A TikTok handoff also stores its immutable target plan snapshot (destination, artifact, account, SHA-256, mode, caption, flags, cover, schedule, and snapshot version); a changed account identity blocks sending with `publish.account_changed` instead of posting to the replacement account. Neither platform can backfill old videos: the owner approves each one on the other-platforms path, and no new revision, master change, or YouTube resend is created.

## One handoff at a time

A video has at most one handoff per destination whose upload has not failed: queued, uploading, waiting to retry, uncertain, or published. Another one is refused with 409 `publication.video_active`. Automatic private handoff ([Automatic Private Handoff](automatic-private-handoff.md)) skips a production whose video is final or has such a handoff.

## Uncertain uploads

An upload interrupted while the bytes were on the way (`publish.upload_interrupted`), or one that has not reported back for 6 hours, may be on the channel already. Its attempt becomes `UNCERTAIN`, not `FAILED`: it is not retried, and it counts as a handoff in progress. The owner checks the channel and records the result with `POST /v1/owner/publications/{id}/resolve` (the review screen has both buttons):

- `{"uploaded": false, "reason": …}`: the attempt becomes `FAILED`, and "Ulangi upload" may try again.
- `{"uploaded": true, "remote_id": …, "reason": …}`: the attempt becomes `PUBLISHED` with that video ID, and the video becomes final as after any upload.

A platform video ID is recorded once (unique `publication_attempt.remote_id`). The intake status shows an uncertain upload as `uploading`, so a sender never takes it as a failure and sends the video again. Finding the upload automatically, without changing what the public sees on YouTube, is a later stage (DM10).

## Language

`language` and `audio_language` are part of the video's identity and come from the package only. The owner can no longer change them at handoff: `publication_plan.overrides` refuses both, and the review screen shows them without a field (DM12).

## Videos made before video_id

Editorial made 16 videos under old IDs (`PH-…` packages, `DEL-…` deliverables). `video_alias` records which video each old ID names. It is written by the backfill (migration `0009`, issue #254) and never changes.

```bash
python -m ve_persistence.video_backfill --map legacy-video-map.json            # dry run
python -m ve_persistence.video_backfill --map legacy-video-map.json --apply    # commit
```

The map is the output of `scripts/map_legacy_videos.py` in `udienz/video-editorial`. It reads `VE_DATABASE_URL`. For each video in the map the backfill creates the family, the video, the aliases, and a `video_package` row for every accepted package revision under the old package ID (the video revision is the first number of the package revision, so `1.5` is video revision 1). A video with a successful YouTube upload becomes final at the time of its first one, with that package revision. `intake_record`, `approval`, `publication`, and `audit_event` are only read, and the run checks that their row counts did not change and that every accepted revision of a mapped package has a video. One `video.backfilled` audit event records the result.

The whole run is one transaction. Without `--apply` it does the same writes and rolls them back, so triggers and constraints judge a dry run like the real one. Problems (an ID that appears twice in the map, a family or video that exists differently, a revision that cannot be linked) roll the run back even with `--apply` and exit 1. Running it again creates no rows except one more `video.backfilled` audit event, which records that run. Published packages whose ID is not in the map are listed, not touched.

After the backfill, intake of a v1 package under a mapped old ID joins its video, and is refused with 409 `intake.video_final` when the video is final, with 409 `intake.revision_regressed` when its video revision is lower than one already accepted, and with 422 `intake.video_revision_invalid` when the package revision does not start with a video revision of 1 or more (such a revision could not join its video and would slip past finality). The approval of a waiting revision of a final video is refused by the database. `GET /v1/videos/{id}` also accepts an old package or deliverable ID.

## Not in this version

- Changing metadata of a final video on the platform (stage T8).
- Recording that a video was removed from the channel; finality never changes.
