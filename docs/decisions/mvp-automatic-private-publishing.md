# Automatic Private Publishing

- Status: Accepted; implemented in #169, off until the owner turns on `auto_private` for a destination
- Decision date: 2026-12-04
- Scope: publishing without a per-video owner approval
- Design: [Automatic Private Handoff](../architecture/automatic-private-handoff.md) (implemented)
- Issues: decided in [#162](https://github.com/udienz/video-engines/issues/162); implementation in [#169](https://github.com/udienz/video-engines/issues/169)
- Changes: the approval gate of [Quality Control, Approval, and Publishing Handoff](../architecture/qc-and-approval.md), for private uploads only
- Amended by: [Studio Automatic Videos Upload as Private Only](studio-automatic-private-only.md) (2026-12-12): Studio Videos use this path with no gate before it; public stays human

## Decision

We decided that the engine may upload a video without a per-video owner approval, **as private only**. Making a video public or unlisted, or scheduling it, still requires the owner's approval.

## Conditions

These are defaults, not confirmed yet. An automatic upload needs all of them:

- Every QC result of the artifact is `PASS`, and the production itself checked it.
- The destination is enabled, holds a credential, and belongs to the package's `brand_id`.
- The visibility is private and there is no publish time, because a scheduled private video becomes public by itself.
- The platform has a private upload. On a platform without one, the approval stays.

## Consequences

- Nothing changes for a destination until the owner turns on `auto_private` there: the code and the database still refuse a publication without an approval, apart from the automatic private one described in the design.
- A leaked submitter token ([Intake Reachable from Outside](mvp-public-intake.md)) will be able to put private videos on a connected channel and spend its upload quota. Nobody outside the channel sees them.
- Publishing adapters must not accept a package field or an override that raises the visibility of an automatic upload.
