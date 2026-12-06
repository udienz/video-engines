# MVP Editorial Intake

- Status: Accepted
- Decision date: 2026-12-01
- Scope: Accepting the editorial boundary, and how packages reach the engine
- Issues: decided in #56; implemented in #71
- Boundary: [Editorial Integration Boundary](../architecture/editorial-integration-boundary.md)

## Decision

We accepted the **boundary** and chose **automatic, service-to-service intake**.

- The ownership split in the boundary document is accepted: Video Editorial owns editorial content and its approval decisions; Video Engines owns jobs, workflow state, scheduling, QC, and publishing.
- The unit that crosses over is a versioned Deliverable Package bound to one exact revision. Importing the same package ID and revision again creates no duplicate. A new revision never overwrites a running production.
- A pipeline in `video-editorial` submits packages to the engine's API with a service credential. A person does not upload each package.
- The engine verifies the decision record binding, that every required asset is registered in Artifact Storage, and its integrity. It does not trust the editorial claim alone.
- An editorial `AUTO_ACCEPT` is not permission to publish. The engine keeps its own approval gate (since 2026-12-04, [Automatic Private Publishing](mvp-automatic-private-publishing.md) allows one exception).
- The Balanced handoff policy (85/100 score, human review for religious content, reviewer independence) stays a proposal owned by `video-editorial`. The engine only needs the decision record and its binding.

## Still open, owned by the engine

How the submitter authenticates, synchronous or asynchronous intake with retries, how a decision record maps to the intake record, and correlation IDs. They are items of the intake design in #71.

## Consequences

- Milestone 3's internal `production-request` contract stays until #71 replaces it.
- The sending side in `video-editorial` is tracked in that repository.

## Status

- 2026-12-01: implemented in #71. The engine-owned items are answered in [Editorial Intake](../architecture/editorial-intake.md), where the choices we have not confirmed yet are marked. The `production-request` contract is removed. The sending side is [udienz/video-editorial#4](https://github.com/udienz/video-editorial/issues/4).
- 2026-12-06: submitters can read the status of their packages (decided in #187, built in #188): [MVP Intake Status](mvp-intake-status.md).
