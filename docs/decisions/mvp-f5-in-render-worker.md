# F5-TTS Narration in the Render Worker

- Status: **Superseded on 2026-12-08 by [Narration Is Spoken Once](mvp-narration-spoken-once.md)**; kept as the record of why. The F5 packages, weights and narrator were removed on 2026-12-25, because Libra is the only voice. Earlier status: We decided this on 2026-12-08 (issue [#230](https://github.com/udienz/video-engines/issues/230)); not yet proven on the target host
- Date: 2026-12-08
- Scope: which voice the `media.render` task narrates with
- Clarifies: [TTS Inside the Render Worker](mvp-tts-in-render-worker.md): narration stays in the render task; this record changes the voice from Piper to F5-TTS.

## Decision

F5-TTS Indonesia v2 (`Eempostor/F5-TTS-INDO-FINETUNE-V2`) is the voice of every video, as it is in `video-editorial` ([DEC-2026-12-05-002](https://github.com/udienz/video-editorial/blob/main/docs/decisions/DEC-2026-12-05-002-tts-indo-v2-default.md), update of 2026-12-08). We chose to run it inside the render task (option B of the discussion) rather than ship narration audio in the bundle (option A).

- `f5_voice.py` speaks each sentence of a scene, joins them into one WAV, and returns one duration per sentence, the same interface as Piper, so the rest of the render is unchanged.
- `VE_RENDER_VOICE_ENGINE` picks `f5` or `piper`. Piper stays as the fallback and for tests.
- The image adds F5 only when built with `WITH_F5=1` (compose default): torch for the CPU, pinned packages, and the weights from pinned Hugging Face revisions with checksums.
- CPU use is capped at 90% of all cores twice: torch uses `VE_RENDER_CPU_FRACTION` (0.9) of the usable cores, and compose limits the container to `VE_RENDER_CPUS`, which `make up-render` sets to 0.9 times the host's cores (5.4 on the 6-core Dell 5070). Docker refuses a limit above the real cores, which is how a 5.4 default failed on a 4-core CI runner.
- The `render` task timeout is 90 minutes (`VE_EXEC_TIMEOUTS_SECONDS`, was 60).
- Memory: plan 8 GB for the host and `VE_RENDER_MEMORY_LIMIT=5g` for the worker.

## Consequences we accept

- **Time.** About 30 minutes of CPU synthesis per 90 s of video (28 and 32 minutes measured on 2026-12-08 with the editorial tools). A render retry synthesizes again; a video near 2 minutes is close to the 90-minute timeout.
- **Memory.** The synthesis process peaked at 3.3 GB for a short scene; the longest scene is not measured.
- **Image size.** About 1.4 GB of weights plus torch.
- **Not reusable.** Narration is still not an artifact; option A would have kept the worker small and the audio reusable.

## Open

- Proof on the Dell: one real render bundle through intake to `SUCCEEDED` with the F5 image, with peak memory and wall time recorded in the [render README](../../workers/render/README.md).
