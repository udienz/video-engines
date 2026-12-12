# render

The render worker (`ve_worker_render`): one editorial render bundle in, one vertical MP4 out. Remotion draws the scenes over a narration that was spoken once by the TTS task (or HyperFrames, when the bundle asks for it and the worker offers it). Part of [M9](../../docs/implementation-roadmap.md#milestone-9-hands-off-production) ([#160](https://github.com/udienz/video-engines/issues/160)).

Start it with `make up-render` in development, or `python -m ve_worker_render` with the [worker settings](../../packages/worker-sdk/README.md). CI uses `make up-render-ci` to build only the render worker with `VE_RENDER_WITH_F5=0`; it does not start the TTS worker or install the F5/Torch stack. This does not change the development or production voice configuration.

## `media.render`

| Item | Value |
|---|---|
| Task type and class | `media.render`, `render` |
| Capability | `media.render` version `1`, `validated` only when every enabled renderer is present |
| Input slots | `bundle`: a `render.bundle` artifact; `narration`: the `audio.narration` artifact of the `media.tts` task |
| Output slot | `video`: MP4 with H.264 and AAC |
| Parameters | `scale` (0.25 to 1, default 1, which is 1080x1920), `max_seconds` (longest narration, up to 600, default 180) |
| Timeout | The central `render` task class timeout (`VE_EXEC_TIMEOUTS_SECONDS`, 90 minutes by default) |
| Progress | Phases `stage`, `narrate` (read the narration), `render`. No percentage |
| Cancellation | The renderer's process group, browser included, is terminated, then killed after 5 seconds |
| Provenance | Adapter version, narration engine, model and reuse key, parameters, input artifact IDs, scene count, duration, timeline |

This task never speaks. It refuses audio spoken from other text than the bundle's.

| Reason code | Class |
|---|---|
| `render.invalid_parameters`, `task.contract_mismatch`, `render.bundle_invalid`, `render.narration_mismatch`, `render.renderer_unavailable` (the bundle names a renderer this worker does not offer and Remotion cannot stand in for it), `render.too_long`, `render.failed`, `render.output_invalid`, `render.music_failed` (the mix of a version 4 music track did not finish) | fatal |
| `render.killed` (stopped by a signal, for example the memory limit), `storage.scratch_full`, `storage.unavailable` | transient |

The workflow [`production-render`](../../config/workflows/production-render.json) runs `narrate` (`media.tts`), then this task, then `media.qc`. It has no transcode step: the renderer already writes H.264 and AAC at the delivery size.

## `media.tts`

The same image runs a second worker with `VE_RENDER_TASK=tts`: [`narration.py`](src/ve_worker_render/narration.py). One `narration.script` in, one `audio.narration` zip out. Libra is the production voice (the workflow names it); F5 and Piper run only when the workflow names it and the worker is set to it, and a worker never switches by itself. Contract, reuse, reason codes: [Narration Lifecycle](../../docs/architecture/narration-lifecycle.md). Operation: [Narration runbook](../../docs/runbooks/narration.md).

| Item | Value |
|---|---|
| Task type and class | `media.tts`, `tts` (timeout 5400 s by default) |
| Capability | `media.tts` version `1`, `validated` only when the configured engine is present |
| Input slot, output slot | `script` (`narration.script`), `narration` (`audio.narration`) |
| Parameters (all required for the engine) | `engine` (`f5`, `libra`, or `piper`), `model`, and `nfe` (8 to 64) for F5 and Piper or `voice` (one of `nina`, `sofia`, `aliya`, `maya`, `omar`, `jon`, `bob`, `sam`) for Libra; another engine's parameter is refused |
| Libra language | Read from the script's `language`, which must be one of the model's 16 (a script in another language fails with `tts.language_unsupported`) |

## Worker settings

| Variable | Default | Meaning |
|---|---|---|
| `VE_RENDER_CONCURRENCY` | 1 | Browser tabs Remotion renders with |
| `VE_RENDER_TASK` | `render` | `render` or `tts`: which worker this container is |
| `VE_RENDER_VOICE` | `/opt/voices/id_ID-news_tts-medium.onnx` | TTS worker only: the Piper voice, with its `.json` beside it |
| `VE_RENDER_NODE_MODULES` | `node_modules` of the Remotion project | Where `remotion` is installed |
| `VE_RENDER_RENDERERS` | `remotion` | Renderers this worker offers, comma-separated: `remotion`, `hyperframes`. A bundle's `renderer` field must be one of them, except that `hyperframes` is drawn by Remotion when only Remotion is offered (`renderer_requested` and `renderer_fallback: unavailable` in the provenance) |
| `VE_RENDER_HYPERFRAMES_DIR`, `VE_RENDER_HYPERFRAMES_NODE_MODULES` | `workers/render/hyperframes` in a checkout | The HyperFrames project and its `node_modules`; the image sets the first |
| `VE_RENDER_REMOTION_DIR` | `workers/render/remotion` in a checkout | The Remotion project; the image sets it |
| `VE_RENDER_VOICE_ENGINE` | `f5` in the worker, `libra` in the dev compose | `f5`, `libra`, or `piper`, the last-resort fallback that must be named; it is never chosen when the named engine is missing. One worker speaks one engine: a Video whose own voice names another engine fails with `tts.engine_unavailable` unless a worker offers it. `f5` needs an image built with `VE_RENDER_WITH_F5=1` (compose default); without its files the capability reports `voice` and `f5_tts` missing |
| `VE_RENDER_F5_DIR`, `VE_RENDER_F5_VOCODER_DIR` | `/opt/f5/tts`, `/opt/f5/vocos` | Where the image keeps the F5 checkpoint, vocab, reference voice, and vocoder |
| `VE_RENDER_CPU_FRACTION` | 0.9 | Share of the usable cores F5 may use (torch threads) |
| `VE_RENDER_WITH_LIBRA` | 1 in compose | Build argument: adds Libra (ONNX, CPU) beside F5 in the same image |
| `VE_RENDER_WITH_F5` | 1 in compose; 0 in `make up-render-ci` | Build argument: adds torch (CPU), the pinned F5 packages, and the weights; CI omits them because it tests rendering from a prebuilt narration artifact |
| `VE_RENDER_CPUS` | `1` in compose, 0.9 times the cores with `make up-render` | Compose CPU limit (5.4 on the 6-core Dell 5070). Docker refuses a value above the cores of the host |
| `VE_RENDER_MEMORY_LIMIT`, `VE_TTS_MEMORY_LIMIT` | `1500m` render, `5g` TTS in compose | Compose memory limits of the two containers |
| `VE_TTS_CPUS` | 1 | Compose CPU limit of the TTS worker; `make up-render` sets 0.9 times the host's cores |

## F5 narration

F5-TTS Indonesia v2 was the voice of every video until 2026-12-12, when the production workflow moved to Libra; it is still supported ([decision](../../docs/decisions/mvp-f5-in-render-worker.md)). `f5_voice.py` speaks each sentence of a scene, joins them into one WAV, and returns one duration per sentence, so captions are timed as with Piper. On the CPU it takes about 30 minutes for 90 s of video (measured 2026-12-08 on the Dell 5070 with the editorial tools: 83 s of voice in 28 min, 93 s in 32 min), and a retry of the render does not synthesize again (the narration is an artifact), and a new revision with the same narration takes the earlier artifact. The number belongs to the TTS worker; it has not been measured with the separate task. The synthesis process peaked at 3.3 GB of memory for a short scene (measured 2026-12-08, not yet for the longest scene), so plan 8 GB for the host.

## Image

[`worker-render.Dockerfile`](../../infrastructure/docker/worker-render.Dockerfile) holds everything a render needs, so the worker runs without a route outside. Python packages come from `uv.lock` (extra `voice`), Node packages from `remotion/package-lock.json`, and the Indonesian voice `id_ID-news_tts-medium` from a pinned revision of [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) with checksums.

Licences to keep in mind:

- `piper-tts` 1.8.0 declares GPL-3.0-or-later on PyPI.
- We checked the voice licence on 2026-11-28. The voice's model card gives its dataset licence only as "See URL", so check it again before relying on it beyond our own videos.
- Remotion has its own licence terms for companies; read them before using it beyond our own use.

## Local render tools

[`local/`](local/README.md) holds the renderers that read a `plan.json` from the editorial skill (Remotion with 3D scene templates, HyperFrames, and a Docker runner). They are separate from the `media.render` worker above.

## Resources

Not measured on a target host yet. What we know:

| Run | Result |
|---|---|
| Command line, one real bundle (109 s), 360x640, 2-core host, no memory limit (#165) | Finished in about 8 minutes |
| Image, one scene of that bundle, 360x640, 1 CPU, 900 MiB limit | Killed after bundling, at the limit |
| Image, same scene, 1200 MiB limit, on the busy 4 GB development VM | Stopped by us after 183 s, when the host had 104 MB left |
| Image, the whole bundle, 1080x1920, 1.5 CPUs, 1200 MiB limit, same VM | Stopped by us after about 80 s for the same reason |
| Image, same scene (7.9 s), 360x640, 1 CPU, 1200 MiB limit, same VM | Finished in 124 s; the container reached the limit without an OOM kill |
| Image, same scene (8.0 s), 1080x1920, 1 CPU, 1200 MiB limit, same VM | Failed after 94 s: OOM kill |
| Image, same scene (8.0 s), 1080x1920, 1 CPU, 1500 MiB limit, same VM with four other site containers stopped | Finished in 161 s, H.264/AAC, decodes without errors; the container reached the limit without an OOM kill |
| Command line, whole version 1 bundle `PH-FRACTAL-004-001` (7 scenes, 109.7 s, 2741 frames), 1080x1920, concurrency 1, 8-core WSL2 host (not the target), 4 GiB cgroup limit | Finished in 232 s (about 11.8 frames per second, narration included), 11.6 MB, passes the QC checks; cgroup peak 2563 MiB |
| Same, version 2 bundle of the same handoff (33 shots, 109.6 s) | Finished in 226 s, 14.7 MB, passes the QC checks; cgroup peak 1582 MiB |

The cgroup peak covers the whole process tree (Python, Piper, Node, Chrome, FFmpeg) and counts page cache, so it is an upper bound; the first run started with a cold cache. The target host (Dell 5070) has not been measured yet.

HyperFrames, 2026-12-06, same host: a 21 s version 2 bundle (525 frames) took 53.9 s with HyperFrames and 50.4 s with Remotion, one worker each; see [Render Bundle](../../docs/architecture/render-bundle.md#implementation-status-1).

HyperFrames against Remotion on the target host (Dell 5070, `dedicated-worker`, 2026-12-12, `scripts/benchmark_render.py`, image from `main` with the browser fix below, `--memory 4g --shm-size 512m --network none`). The bundle is the version 1 bundle `DEL-STORY-002-001` r1.2 (7 scenes, 300 words, SVG and one JPG, 1080x1920, 30 fps) with a silent narration of 115 s (2.6 words per second), so the sound is not real; the picture work is. One run each, nothing else heavy on the host except the idle control plane:

| Renderer, CPUs | Wall time | Peak memory (process tree, includes page cache) | Child CPU | Output |
|---|---|---|---|---|
| Remotion, 6 | 264.9 s | 2,335 MB | 146 s | 7.7 MB |
| HyperFrames, 6 | 311.5 s | 1,358 MB | 264 s | 3.4 MB |
| Remotion, 1 | 382.0 s | 2,184 MB | 175 s | 7.7 MB |
| HyperFrames, 1 | 431.1 s | 1,249 MB | 282 s | 3.4 MB |

HyperFrames is 13 to 18 % slower and uses about 40 % less memory. The output is half the size; we did not compare the pictures, so we do not know whether that is the encoder settings or a visible difference. The report's `phase_seconds` do not add up to the wall time (render 0.3 to 0.7), so only the totals are used. Not measured: a version 2 bundle with shots, a bundle with images only (no SVG), more than one run per cell, and the memory of two renders at once. HyperFrames still refuses version 3 clips and `scale` other than 1.0.

A first attempt failed at once with `Chrome not found`: the image build put the browser under `/root/.cache`, which the worker user (uid 10001) cannot read, because `PUPPETEER_CACHE_DIR` has no effect on `hyperframes browser ensure`. The Dockerfile now sets `HYPERFRAMES_CACHE_DIR=/opt/hyperframes/chrome`, makes it readable, and fails the build when the browser is not under that folder.

The image takes about 1.7 GB of disk before FFmpeg, which version 3 clips need and which we added without measuring the new size. The default memory limit of 1500 MiB is the smallest one that finished the 1080x1920 scene; it is not a measured need for a whole video. CI renders a few seconds at 1080x1920 in the image, without a network, and prints the time and peak memory of its runner.

## Render one bundle by hand

```bash
(cd workers/render/remotion && npm ci)          # Node 22; Remotion downloads a headless Chrome
uv sync --locked --all-packages
uv run python -m ve_worker_render.bundle bundle.zip out.mp4 --narration narration.zip
```

`narration.zip` is the `audio.narration` artifact of the `narrate` task; the render does not speak. `--scale 0.3333333333333333` renders a 360x640 draft.

## Bundle

A zip with `bundle.json` (`schema_version` 1; versions 2 and 3 are in [Render Bundle](../../docs/architecture/render-bundle.md); version 3 shots may hold stock video clips, which the worker trims, crops, and re-encodes without audio with FFmpeg before the render, `title`, `fps`, 1080x1920, and `scenes` with `narration`, `screen_text`, and `images`) and the image files. `video-editorial` builds it (`scripts/build_bundle.py`). The narration decides how long each scene lasts; images of a scene share its time and cross-fade; captions follow the voice sentence by sentence: Piper reports the length of each sentence, and inside a sentence the caption advances by text length, in pieces of at most seven words. Piper does not give word timings for this voice (`include_alignments` returns none), so a caption is exact at a sentence boundary and approximate inside a sentence. If the voice reports no usable sentence timing, the captions fall back to text length over the whole scene. The contract does not change: the sentence timing is computed in the worker and is not part of the bundle.

## Untrusted input

Only files that `bundle.json` names are read, images are written under generated names, sizes and counts are bounded, and nothing from a bundle is executed. SVG images are drawn by the browser as images, so their scripts do not run, and the worker's network has no route outside.

## Not done yet

Captions timed per word (sentence timing is done), pictures that change at a chosen sentence instead of sharing the scene's time evenly, and measurements on the target host. A separate TTS task is only a proposal: keep Piper inside `media.render` for MVP unless target-host profiling or audio-reuse requirements justify another worker ([#159](https://github.com/udienz/video-engines/issues/159), [decision proposal](../../docs/decisions/mvp-tts-in-render-worker.md)). HyperFrames is implemented but off by default; its optional image build and target-host measurement remain open (#175). Bundle v3 clips are Remotion-only. The bundle format is in [Render Bundle](../../docs/architecture/render-bundle.md).

## Timeline metadata

The output's provenance carries `timeline`: for every scene its `start_seconds` and `end_seconds` on the video clock, and, when the voice reports per-sentence timing (Piper and F5 both do), each sentence with its own `start_seconds` and `end_seconds`. The values are recorded from the synthesis, not estimated afterwards, so the dashboard can show them directly. Times are rounded to whole frames.
