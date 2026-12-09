# Video Finality

- Status: Implemented (issue #252). Stage T3 of the video domain model plan in `udienz/claude-project` (`docs/superpowers/plans/2026-12-09-video-domain-model.md`), following decisions DM10, DM11, and DM12 there.
- Code: [`ve_orchestrator.video_finality`](../../services/orchestrator/src/ve_orchestrator/video_finality.py), [`ve_orchestrator.publishing`](../../services/orchestrator/src/ve_orchestrator/publishing.py), migration `0008`

A video sent with intake v2 ([Editorial Intake](editorial-intake.md#videos-intake-request-v2)) is final once it is on its brand's YouTube channel. A final video is not produced, approved, or uploaded again; a change needs a new video with a new `video_id`. Packages sent with v1 have no video and are not affected.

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

## One handoff at a time

A video has at most one handoff per destination whose upload has not failed: queued, uploading, waiting to retry, uncertain, or published. Another one is refused with 409 `publication.video_active`. Automatic private handoff ([Automatic Private Handoff](automatic-private-handoff.md)) skips a production whose video is final or has such a handoff.

## Uncertain uploads

An upload interrupted while the bytes were on the way (`publish.upload_interrupted`), or one that has not reported back for 6 hours, may be on the channel already. Its attempt becomes `UNCERTAIN`, not `FAILED`: it is not retried, and it counts as a handoff in progress. The owner checks the channel and records the result with `POST /v1/owner/publications/{id}/resolve` (the review screen has both buttons):

- `{"uploaded": false, "reason": …}`: the attempt becomes `FAILED`, and "Ulangi upload" may try again.
- `{"uploaded": true, "remote_id": …, "reason": …}`: the attempt becomes `PUBLISHED` with that video ID, and the video becomes final as after any upload.

A platform video ID is recorded once (unique `publication_attempt.remote_id`). The intake status shows an uncertain upload as `uploading`, so a sender never takes it as a failure and sends the video again. Finding the upload automatically, without changing what the public sees on YouTube, is a later stage (DM10).

## Language

`language` and `audio_language` are part of the video's identity and come from the package only. The owner can no longer change them at handoff: `publication_plan.overrides` refuses both, and the review screen shows them without a field (DM12).

## Not in this version

- Packages sent with v1 are linked to a video only after aliases for legacy IDs exist (stage T5).
- Changing metadata of a final video on the platform (stage T8).
- Recording that a video was removed from the channel; finality never changes.
