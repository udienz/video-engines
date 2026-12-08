# Narration Is Spoken Once

- Status: We decided this on 2026-12-08; implemented and tested with a stand-in voice, not run with F5 on the target host
- Date: 2026-12-08
- Scope: where and how often narration becomes audio
- Supersedes: [TTS Inside the Render Worker](mvp-tts-in-render-worker.md) and [F5-TTS Narration in the Render Worker](mvp-f5-in-render-worker.md)

## Decision

Narration becomes audio in exactly one place: a `media.tts` task of its own, spoken with F5-TTS Indonesia v2. Its result is the `audio.narration` artifact, which alignment, captions, and rendering read. The render task no longer carries a voice. Editorial supplies the script and never production audio.

We chose a separate task in the same workflow (not F5 inside the render task with a cache, and not audio shipped by editorial) because a retry or a new revision can then reuse the artifact through the platform's own means: edges between tasks and the artifact store. Details are in [Narration Lifecycle](../architecture/narration-lifecycle.md).

F5 is the voice and the default. Piper is the last-resort fallback: a workflow must name it, and a worker never switches to it when F5 is missing.

## What changed from the two earlier records

| Earlier | Now |
|---|---|
| Narration stays inside `media.render` | A separate `media.tts` task; render reads its artifact |
| A render retry synthesizes again | A retry reuses the artifact; speech repeats only when narration, engine, model, or `nfe` changes |
| `VE_RENDER_VOICE_ENGINE` defaulted to Piper in code | F5 everywhere; Piper only by name |
| Editorial and engines each made speech | Only engines does; editorial imports the artifact |

The revisit triggers of the earlier record (a second renderer needs the audio before rendering, several workflows need the same narration, TTS retried apart) all happened, which is why this record replaces it.

## Consequences we accept

- Time: about 30 minutes per 90 s of video on CPU, once. A new revision with the same narration does not pay it again.
- One more worker process (same image, `VE_RENDER_TASK=tts`) and one more enrollment in compose.
- The render worker can run with a smaller memory limit; we have not measured the new figure.
- A package carries a second asset (`narration-script`), so editorial and engines change together; the producer's fixture is kept byte-identical in both repositories.

## Open

- F5 in the TTS worker on the Dell: one real production, with wall time and peak memory, in the [render README](../../workers/render/README.md).
- Word-level alignment stored with the artifact.
