# Media Protection and Publication Plan

- Status: Implemented (issue [#704](https://github.com/udienz/video-engines/issues/704)), not yet deployed
- Code: [`ve_orchestrator.protection`](../../services/orchestrator/src/ve_orchestrator/protection.py), [`ve_orchestrator.description_footer`](../../services/orchestrator/src/ve_orchestrator/description_footer.py), [`ve_worker_media.protect`](../../workers/media/src/ve_worker_media/protect.py), [`ve_api.video_protection`](../../services/api/src/ve_api/video_protection.py), migration `0043`

Every video published from now on carries one shared logo, a perceptual fingerprint and the links to the official channels. Videos already published do not change on their platform.

## From master to publication

The production workflow ends with a clean master, as before. A pass in the API, every 10 seconds, then starts a second workflow for it (the API writes the plan of the run to the artifact store; the orchestrator mounts the store read-only):

1. `protect` (`media.protect`, class `ffmpeg`) draws the logo and writes a `protection.report` with the fingerprint.
2. `check` (`media.qc`) applies the production's quality limits to the protected file. A Short declared as 1080×1920 must still be 1080×1920, even when a queued workflow carries the old Instagram delivery hint.

Only that protected copy can be approved, handed off, uploaded or retried. The check is made where the publication is recorded (`require_protected`), apart from the quality check, so a QC override does not open a way around it. Automatic private handoff, scheduled uploads and the direct API pass through the same place. An upload queued for an unprotected file before this existed fails with `publish.unprotected`.

One approved file serves all destinations. For brands with an Instagram destination, the worker writes an MP4 with the index first, no edit lists and AAC at 128 kbps unless the audio already fits. It preserves the master's dimensions, frame rate and duration. Only the logo is resized.

Meta has fetched the file over the public path at about 0.5 MB/s and timed out after about 120 seconds, sometimes publishing a partial Reel. The worker targets 25 MB per transfer, about 50 seconds at that speed. It sets a duration-based ceiling on H.264 encoding at CRF 18, reserving space for audio, a two-second encoder buffer and container overhead. Detailed scenes in long clips may show more compression. The 25 MB target is local to this transfer path.

To replace a 720p copy made from a 1080p master, run protection again on the clean master after updating the media worker and API. Check the new dimensions and QC result before approval. Retrying the upload would reuse the old bytes.

The master is kept and only read. A retry, or "protect again" with a new logo, starts from it, so a logo is never drawn twice and nothing upstream is rendered again. A new protected copy needs a new approval.

`VE_MEDIA_PROTECTION=0` turns all of this off, including the channel requirement below. It exists for development and tests; the default is on.

## The logo

The owner uploads it in Settings, under Video protection. The dashboard accepts PNG with transparency, or SVG, which the browser rasterizes; the server stores PNG only, each side 128 to 2048 px, at most 1.5 MiB. Every saved version is kept and audited. A run records the version it used.

Width is 4 to 8 percent of the frame's width (default 6, three quarters of it for a wide video). Opacity is 0.5 to 1 (default 0.85) and is raised where the picture behind the logo is close to it in brightness. The logo stands still within a scene and moves to another safe zone at the next one; without scene times it moves every 8 seconds. The zones keep clear of titles, captions and the buttons of a vertical player. Nothing looks at the picture, so a logo can cover a subject that sits in a zone.

Without a logo, production still renders the master. The video waits as "waiting for logo" and protection starts by itself once a logo is saved.

## Fingerprint and suspect check

Each protected file has its SHA-256 and a `dhash256-center-1fps` v1 fingerprint: one difference hash per second of the middle band of the picture. Settings, Video, Video protection compares a suspect file with every protected output and answers exact, candidate or no match. The file is not kept.

Measured on 20 produced videos: re-encoded, resized and trimmed copies and copies with another logo matched fully; a 6 percent crop on each edge scored 0.47, below the 0.6 needed; unrelated videos scored at most 0.38. Mirroring, rotation and picture-in-picture are not found. A match says two videos look alike; it is not proof of ownership.

## Description footer

Settings, Publishing, Description footer holds the official channel of each destination, an optional text and up to 12 public links. Nothing of it is written in the code. Each enabled YouTube destination must name its channel before anything can be handed off (`footer.channel_missing`); production is not affected.

The handoff stores the footer in `publication_plan.footer`, so a retry and a later metadata edit send the same block. It is added under the description and its localizations without repeating links already there. Nothing is cut: when the result exceeds the platform limit, the handoff is refused with `publish.footer_too_long`. YouTube does not make links in a Shorts description clickable.

## Publication plan and one approval

When the handoff package names a brand and platforms, QC & Approval shows the targets read only, with their readiness, the protection state and the outgoing description. One action approves the file for every ready target and records all publications or none (`POST /v1/owner/publication-approvals`). It is refused when the bytes or the targets changed since they were shown. Without a package, the owner picks a destination as before.

Targets approved together finish independently, also after the YouTube upload has made the video final ([Video Finality](video-finality.md#other-platforms-after-finality)).

A video published before it carried the logo can be prepared for another platform: the inventory page of the video offers a protected copy made from the published master, which is re-encoded and not rendered again. It gets its own check and approval. The owner can also protect a master again after its protected copy was published, to make a new file to another platform or to replace a post that published the wrong file. The automatic protection pass never does this by itself.

## Cost

Protection is one more H.264 encode (CRF 18, preset medium) on the media worker. On the production host a 56 s video took 22 s of wall time (96 CPU seconds) and a 72 s video 48 s (204 CPU seconds). The fingerprint adds about 5 s. Audio is copied, not encoded again, when MP4 can carry it. The protected file is stored next to the master.

## Rollout

1. Apply migration `0043` and deploy the control plane and the media worker together. A media worker without the `media.protect` capability leaves protection waiting.
2. Upload the shared logo in Settings, under Video protection.
3. Fill in the channel address of each YouTube destination in Settings, under Publishing, Description footer.
4. To check suspect videos larger than 2 MB, let the public proxy accept them on that one route ([nginx example](../../infrastructure/networking/nginx-owner-api.conf.example)).

A rendered video that was not handed off yet gets a protected copy from its existing master. One that was approved but not uploaded is not replaced silently: it needs the protected copy and a new approval.
