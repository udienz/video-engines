# MVP TTS and Render Worker Boundary

- Status: Proposed; owner confirmation pending
- Proposal date: 2026-12-06
- Scope: Whether Indonesian narration synthesis should be a separate Video Engines task/worker or remain inside `media.render`
- Issue: [#159](https://github.com/udienz/video-engines/issues/159)

## Context

The current render worker runs Piper on CPU to synthesize narration, then renders the scenes with Remotion (or optional HyperFrames). The workflow has one `media.render` task followed by `media.qc`; narration WAV files and sentence cues are temporary inputs to the renderer, not separately promoted artifacts.

The open issue #159 originally proposed a separate TTS worker. The current implementation already has Piper integrated into the render worker, but it does not provide word-level timings for the selected Indonesian voice. Captions use sentence timing plus approximate text-length distribution inside each sentence.

## Options

### A. Keep Piper inside `media.render` (recommended for MVP)

**Benefits**
- One task, one worker image, and one durable output artifact; no intermediate narration artifact or additional workflow edge.
- Cancellation, retry, scratch cleanup, and provenance remain within the render task's existing lifecycle.
- No new scheduler capability, queue, worker admission policy, or artifact retention contract.
- Avoids spending memory and CPU on another always-ready worker before the target host is measured.

**Costs**
- Piper consumes CPU and memory in the render task alongside FFmpeg/Chromium/Remotion.
- A retry of the render task may synthesize the same narration again.
- TTS cannot be scaled or retried independently, and generated audio cannot be reused across separate render jobs without additional caching.

### B. Add a separate `media.tts` task and worker

**Benefits**
- TTS and rendering can be admitted, limited, retried, and scaled independently.
- The generated audio becomes a reusable artifact; visual-only revisions could reuse it.
- TTS failures can be retried without repeating rendering, and vice versa.

**Costs**
- Requires a new task type/capability, worker image/runtime, workflow edge, input/output contracts, artifact promotion and retention, cancellation/retry semantics, and additional operational monitoring.
- Adds an extra durable artifact and handoff between tasks; the scheduler must ensure audio and word/sentence timing belong to the exact package revision.
- Does not by itself provide word-level alignment. Piper's current voice does not return word timings; a forced aligner or another timing component would still be needed.
- Without target-host profiling, splitting may move resource contention rather than solve it, while increasing memory and operational overhead.

### C. Separate alignment only

A forced aligner could be a separate post-synthesis task if word-level captions become a concrete requirement. It is not justified as part of the initial split: first establish whether sentence-level timing is insufficient for the intended deliverables and benchmark an aligner on Indonesian narration.

## Evidence available

- `workers/render/README.md` records a full version 2 bundle (about 110 seconds) rendered with Piper and Remotion on an 8-core WSL2 development host in 226 seconds, with a 1,582 MiB cgroup peak. This is not the target Dell 5070.
- A single 8-second 1080x1920 scene finished in 161 seconds with a 1,500 MiB limit on the development VM; the same scene was OOM-killed at 1,200 MiB. These measurements cover the whole render process tree, not Piper separately.
- No target-host profile isolates Piper CPU time, peak memory, queue wait, or contention with Chromium/FFmpeg.
- The current Piper voice reports sentence timing but no word alignments. A separate worker would not change that fact.
- `piper-tts` 1.8.0 declares GPL-3.0-or-later. The selected voice model card's dataset license is described only as “See URL”; licensing remains a separate blocker before broader distribution.

## Proposed boundary

Keep Piper inside `media.render` for the MVP. Do not add a standalone TTS worker or workflow node now. Keep the adapter boundary inside the render worker so a later split remains possible without changing editorial bundle contracts.

Revisit this proposal only when at least one measurable trigger is met:
1. Target-host profiling shows Piper materially reduces render throughput or causes resource-admission failures that cannot be solved by render concurrency/limits.
2. Multiple workflows need the same generated narration artifact, so reuse avoids repeated synthesis.
3. Independent TTS retry or scheduling is required by an observed production failure mode.
4. Word-level captions are required and an aligner has been benchmarked on Indonesian narration.

Before any split, measure Piper separately from the renderer on the target host: synthesis wall time, CPU time, peak RSS, output size, and the effect on end-to-end render time. Record the exact voice revision and its license evidence.

## Consequences if accepted

- `media.render` remains the single task that synthesizes narration and renders the MP4.
- No separate TTS worker, task type, queue, or durable audio artifact is added for MVP.
- Sentence-level timing remains the current behavior; word-level alignment is a separate capability and is not implied by this decision.
- Target-host profiling and voice-license verification remain required; this proposal does not declare production readiness.
