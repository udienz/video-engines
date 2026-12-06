# TTS Inside the Render Worker

- Status: default, not confirmed by the owner yet (issue [#159](https://github.com/udienz/video-engines/issues/159))
- Date: 2026-12-06
- Scope: where Indonesian narration is synthesized: in the render task, or in a worker of its own

## Decision

Narration stays inside the `media.render` task. Piper (`id_ID-news_tts-medium`) runs in the same worker process tree as Remotion or HyperFrames, reads each scene's text, and its audio is muxed into the video there. We add no separate `media.tts` task type and no second worker image until a measurement on the target host shows a reason (see "When to revisit").

This is what the code already does; the record states it so that #159 stops looking like missing work. The #159 checklist item "Task type, capability, adapter, and tests" is met by `media.render` ([adapter](../../workers/render/src/ve_worker_render/adapter.py), `tests/unit/test_render_adapter.py`, `tests/integration/conformance/test_production_pipeline.py` with a fake speaker). Word timings and measurement stay open.

## Options

| | A. In the render task (chosen) | B. Separate `media.tts` task and worker |
|---|---|---|
| Moving parts | One task, one image, one capability | Two task types, a workflow edge, an audio artifact, and a second image or capability |
| Sync of picture and voice | Scene length comes from the voice duration in the same process; no artifact round trip | The audio artifact must carry per-sentence timings as a new contract, then the render task reads them |
| Failure handling | One attempt, one retry policy, one HOLD reason | Two attempts to retry and two timeouts; a half-finished pair needs rules |
| Reuse of narration | Not reusable without re-rendering | Audio can be reviewed, re-timed, or reused by another renderer |
| Scaling | A render slot carries the TTS cost (CPU, short) | TTS can run on a node that cannot render |
| Cost on the target host | Whole renders take minutes (226 to 232 s for a 110 s video on an 8-core WSL2 host, narration included; [render README](../../workers/render/README.md#resources)). Piper's own share was never timed separately, and nothing is measured on the Dell 5070 | Adds a scratch copy and an artifact promotion per video |
| Contract change | None | New artifact kind and bundle or workflow changes |

## Reasons

1. We have no measurement that says TTS is the bottleneck, so the scaling argument for B has no data behind it. The first target-host run must time Piper separately (the benchmark in #49 should record it); until then this reason is an absence of evidence, not evidence of a small share.
2. Sentence timings drive scene length and captions. Keeping them inside one process avoids inventing a timing contract that nothing else needs today.
3. HyperFrames reuses the same narration join, so a second renderer did not need a TTS worker either ([Render Bundle](../architecture/render-bundle.md)).
4. One worker keeps the failure model of [Worker Failure and Recovery](mvp-worker-failure-recovery.md) unchanged.

## Consequences

- The voice file and `piper-tts` ship in the render image, pinned with checksums; the worker advertises `media.render` as `validated` only when Remotion, the voice, and Piper are present. A missing voice is a visible capability failure, not a silent skip.
- `piper-tts` is GPL-3.0-or-later and the voice's dataset licence is only "See URL" in its model card. Both are recorded in the render README. Using the voice beyond our own videos needs a licence check first.
- The captions inside a sentence are approximate (Piper gives no word timings for this voice). A forced-alignment step would be a new component and needs its own measurement and record.

## When to revisit

Open a new record, and split the worker, only when one of these is measured and written down:

- Piper takes more than about a tenth of the render wall time on the target host, or it blocks a render slot that other work needs.
- A second renderer or a review step needs the audio before rendering.
- Narration must run on a node that cannot render.
- Word-level alignment is required and needs a heavier model than the render image should carry.

## Owner decision

Listed in the owner actions as **C2**: confirm that TTS stays inside the render worker. Until confirmed this is our default.
