# render

The render worker (`ve_worker_render`): one editorial render bundle in, one portrait or landscape MP4 out. Remotion draws the scenes over a narration that was spoken once by the TTS task (or HyperFrames, when the bundle asks for it and the worker offers it). Part of [M9](../../docs/implementation-roadmap.md#milestone-9-hands-off-production) ([#160](https://github.com/udienz/video-engines/issues/160)).

Start it with `make up-render` in development, or `python -m ve_worker_render` with the [worker settings](../../packages/worker-sdk/README.md). CI uses `make up-render-ci` to build only the render worker; it does not start the TTS worker. This does not change the development or production voice configuration.

## `media.render`

| Item | Value |
|---|---|
| Task type and class | `media.render`, `render` |
| Capability | `media.render` version `1`, `validated` only when every enabled renderer is present |
| Input slots | `bundle`: a `render.bundle` artifact; `narration`: the `audio.narration` artifact of the `media.tts` task |
| Output slot | `video`: MP4 with H.264 and AAC |
| Parameters | `scale` (0.25 to 1, default 1 uses the bundle dimensions), `max_seconds` (longest narration, up to 3600, default 600; Studio sends the owner's limit for a long video) |
| Timeout | The central `render` task class timeout (`VE_EXEC_TIMEOUTS_SECONDS`, 90 minutes by default), longer in proportion when `max_seconds` is over 600 |
| Progress | Phases `stage`, `narrate` (read the narration), `render`. No percentage |
| Cancellation | The renderer's process group, browser included, is terminated, then killed after 5 seconds |
| Provenance | Adapter version, narration engine, model and reuse key, parameters, input artifact IDs, scene count, duration, timeline |

This task never speaks. It refuses audio spoken from other text than the bundle's.

| Reason code | Class |
|---|---|
| `render.invalid_parameters`, `task.contract_mismatch`, `render.bundle_invalid`, `render.narration_mismatch`, `render.renderer_unavailable` (the bundle names a renderer this worker does not offer), `render.capability_gap` (the bundle names HyperFrames for a feature the page does not draw; `detail.gaps` names it), `render.animation_story_required` (the isolated animation worker received a bundle without a supported animation template), `render.too_long`, `render.failed`, `render.output_invalid`, `render.music_failed` (the mix of a version 4 music track did not finish) | fatal |
| `render.killed` (stopped by a signal, for example the memory limit), `storage.scratch_full`, `storage.unavailable` | transient |

## Map zoom clip

[`map_zoom.py`](src/ve_worker_render/map_zoom.py) makes a camera move from a wide region down to one place, for example Indonesia, then East Java, then the Bromo crater, as an H.264 clip without audio. It uses open data only and needs no key: Sentinel-2 true colour (10 m) from the public `sentinel-cogs` bucket, Copernicus DEM GLO-30 near the place, and Terrarium tiles for the wide levels. Google Maps and Earth are not used.

- The scene date is picked automatically: the newest scene that covers the 12 km around the place completely and has at most 0.5% cloud, shadow or cirrus in 40 km, looked for up to 14 months back. `map.no_scene` means no scene qualified.
- `credits()` returns the credit lines for the video description ("Contains modified Copernicus Sentinel data <year>", the Copernicus DEM credit, and the Terrarium sources); the clip also carries a short credit line.
- A failure raises `MapZoomError` with a stable reason (`map.no_scene`, `map.scene_list_failed`, `map.data_unavailable`, `map.libraries_missing`, `map.encode_failed`). The caller shows the scene's picture instead, so a missing map never holds a video.
- The images need `numpy`, `rasterio`, `opencv-python-headless` and `Pillow` in the worker image; `map_zoom.available()` says whether they import. Downloaded tiles are cached in `VE_MAP_CACHE`.
- Do not use the EOX Sentinel-2 cloudless layers from 2018 on: they are CC BY-NC-SA 4.0, non-commercial only.
- Not wired yet: choosing a map scene in the planner, the bundle clip path (version 3 crops clips to the picture area), and the image dependencies. Checked on 2026-12-31: a 9 s, 1080×1920 sample for Bromo renders in about 2.5 minutes on a 4-core container.

The workflow [`production-render`](../../config/workflows/production-render.json) runs `narrate` (`media.tts`), then this task, then `media.qc`. It has no transcode step: the renderer already writes H.264 and AAC at the delivery size.

The isolated `worker-render-3d` deployment sets `VE_RENDER_3D_ONLY=1`. It advertises only `media.render.3d`, rejects bundles without a production 3D template, and requires the pinned Remotion, Three.js, React Three Fiber, and reviewed template manifests (`phone_mockup@1`, `city_blocks@1`, `wave_field@1`, `orbit_object@1`, `exploded_assembly@1`, `phyllotaxis@1`, and `solar_system@1`). The Sun–Earth template is schematic, not to scale. Its workflow is [`production-render-3d`](../../config/workflows/production-render-3d.json): 1920×1080, H.264/AAC, up to 600 seconds. Give this worker its own Gateway identity and scratch directory; do not reuse the ordinary render worker token or mount.

The isolated animation worker uses `VE_RENDER_ANIMATION_ONLY=1` and requires `VE_ENVIRONMENT=production`. Its `animation` Docker target installs the local Remotion prototype and pinned Three.js dependencies into `/opt/remotion-animation`. It advertises `story-run@1`; `story-run-2.5d@1` and `scene-deck@1` are added only when their component checksums match `local/remotion/src/prototype/SHA256SUMS`. For `cartoon-2.5d`, fixed-cast stories use `story-run-2.5d@1`; diagram and other declarative scenes can use `scene-deck@1`, whose bounded per-element depth produces layered camera parallax. The scene deck uses declarative SVG primitives and does not evaluate bundle markup or scripts. It refuses the dev-only `timun-mas-chase@1` format. Keep it separate from the general render and 3D workers, with a dedicated Gateway identity and scratch directory. The Dell Compose service limits it to two CPUs and 4 GiB of memory.

The universal worker (`VE_RENDER_UNIVERSAL=1`, Docker target `universal`) is the node's single
render role: the standard Remotion project gains the animation prototype, so a version 5 bundle is
drawn by `ChaseBundle` and every other version by `Bundle`, and the same container answers
`media.qc` and `media.transcode` from [`universal.py`](src/ve_worker_render/universal.py). It
advertises each style with its own tools named, so a missing three.js refuses 3D work and nothing
else, and it refuses a bundle it cannot draw (`render.bundle_invalid`) instead of drawing it
badly. Offering HyperFrames for ordinary 2D work does not revoke the animation templates: those
compositions exist only in the Remotion project, and a version 5 or 6 bundle is refused unless it
names `remotion` as its renderer. A bundle that names HyperFrames for a feature the page does not
draw (the 21-template 3D catalogue, a `compose@1`/`compose@2` scene whose GLB cannot be loaded)
is refused as `render.capability_gap` with the feature named; the
worker never draws it with Remotion instead. What each backend draws is advertised in the
capability's `details.renderer_features`: for HyperFrames `2d`, `captions`, `transitions`, `clips`,
`landscape`, `scale`, plus `scene-deck@1`, and — only when the image carries three's build, its GLB
loader and the shared scene modules — `compose@1`, `compose@2`, `glb`, `story-run@1` and
`story-run-2.5d@1`. One attempt runs at a time, so a QC job delays a render rather than competing with it.

The worker keeps the generic `media.render.animation` capability for Studio preflight and separately advertises `media.render.animation.template.<name>.v<version>` for each validated template (for example, `story-run@1` becomes `media.render.animation.template.story-run.v1`). Bundle template IDs keep `@`; capability names use a dotted version segment. Template-specific workflow tasks require that capability, so older workers with only the generic capability cannot claim a template-bound render.

## `media.tts`

The same image runs [the Libra narrator](src/ve_worker_render/narration.py) with `VE_RENDER_TASK=tts`. It reads one `narration.script` and writes one `audio.narration` archive. If Libra is unavailable, synthesis stops.

| Item | Value |
|---|---|
| Task type and class | `media.tts`, `tts` (timeout 5400 s by default) |
| Capability | `media.tts` version `1`, `validated` only when the configured engine is present |
| Input slot, output slot | `script` (`narration.script`), `narration` (`audio.narration`) |
| Required parameters | `engine: libra`, `model: Libra-TTS` and `voice` (one of `nina`, `sofia`, `aliya`, `maya`, `omar`, `jon`, `bob`, `sam`) |
| Libra language | Read from the script's `language`, which must be one of the model's 16 (a script in another language fails with `tts.language_unsupported`) |

## Worker settings

| Variable | Default | Meaning |
|---|---|---|
| `VE_RENDER_CONCURRENCY` | 1 | Browser tabs Remotion renders with |
| `VE_RENDER_TASK` | `render` | `render` or `tts`: which worker this container is |
| `VE_RENDER_ANIMATION_ONLY` | unset | `1` selects the isolated production worker for supported animation templates; requires `VE_ENVIRONMENT=production` |
| `VE_RENDER_UNIVERSAL` | unset | `1` makes one isolated production worker serve every style and the media tasks: it advertises `media.render`, `media.render.3d` and `media.render.animation` with their template capabilities, plus `media.qc` and `media.transcode`, and each bundle is drawn by the composition its schema version names. Exclusive with the two modes above; requires `VE_ENVIRONMENT=production` |
| `VE_RENDER_LIBRA_DIR` | `/opt/libra` | Directory containing the Libra model |
| `VE_RENDER_NODE_MODULES` | `node_modules` of the Remotion project | Where `remotion` is installed |
| `VE_RENDER_RENDERERS` | `remotion` | Renderers this worker offers, comma-separated: `remotion`, `hyperframes`. A bundle's `renderer` field must be one of them, except that `hyperframes` is drawn by Remotion when only Remotion is offered (`renderer_requested` and `renderer_fallback: unavailable` in the provenance) |
| `VE_RENDER_HYPERFRAMES_DIR`, `VE_RENDER_HYPERFRAMES_NODE_MODULES` | `workers/render/hyperframes` in a checkout | The HyperFrames project and its `node_modules`; the image sets the first |
| `VE_RENDER_REMOTION_DIR` | `workers/render/remotion` in a checkout | The Remotion project; the image sets it |
| `VE_RENDER_VOICE_ENGINE` | `libra` | Workers reject any other value at startup. |
| `VE_RENDER_CPU_FRACTION` | 0.9 | Share of the usable cores for Libra inference |
| `VE_RENDER_WITH_LIBRA` | 1 in compose | Build argument: adds Libra (ONNX, CPU) to the image |
| `VE_RENDER_CPUS` | `1` in compose, 0.9 times the cores with `make up-render` | Compose CPU limit (5.4 on the 6-core Dell 5070). Docker refuses a value above the cores of the host |
| `VE_RENDER_MEMORY_LIMIT`, `VE_TTS_MEMORY_LIMIT` | `1500m` render, `5g` TTS in compose | Compose memory limits of the two containers |
| `VE_TTS_CPUS` | 1 | Compose CPU limit of the TTS worker; `make up-render` sets 0.9 times the host's cores |

## Historical synthesis provenance

F5 and Piper values in older workflow records and artifacts are historical. New production synthesis accepts Libra only; the worker fails other engine requests with `tts.engine_unavailable` before speaking. Existing valid narration archives remain readable and reusable. Do not build or configure a fallback engine.

## Image

[`worker-render.Dockerfile`](../../infrastructure/docker/worker-render.Dockerfile) holds everything a render needs, so the worker runs without a route outside. Python packages come from `uv.lock` (extra `voice`), and Node packages from `remotion/package-lock.json`. Production TTS model files are Libra and are fetched at their pinned revision with checksums.

The default image target is `universal`, which adds the animation prototype and caption to the standard Remotion project. A plain `docker build` or a Compose build without `target:` therefore cannot produce a render image that silently lacks the 2D/2.5D templates. The TTS worker uses the same default image and ignores the prototype.

Licences to keep in mind:

- Remotion has its own licence terms for companies; read them before using it beyond our own use.

## Local render tools

[`local/`](local/README.md) holds the renderers that read a `plan.json` from the editorial skill (Remotion with 3D scene templates, HyperFrames, and a Docker runner). They are separate from the `media.render` worker above.

The `compose@2` golden fixtures live beside the local Remotion renderer:
[`local/fixtures/compose2/`](local/fixtures/compose2/README.md) renders layered 2D, 2.5D and 3D
scenes with the real renderer and records what each run measured.

## Resources

Production on the Dell 5070, successful attempts up to 2026-12-24 (`task_attempt`):

| Class | Attempts | Median | p95 | Longest | Timeout |
|---|---|---|---|---|---|
| `render` | 124 | 350 s | 988 s | 3925 s | 5400 s, longer for long videos |
| `tts` (all engines) | 109 | 318 s | 2541 s | 4052 s | 5400 s |
| `qc` | 124 | 5 s | 13 s | 23 s | 900 s |
| `ffmpeg` | 5 | 20 s | 26 s | 27 s | 1800 s |

Libra narration took at most 4.1 times the audio length (85 uncached runs, longest audio 727 s),
so 900 s of narration stays under the `tts` timeout. We kept every default: nothing measured calls
for another value. Two tasks on one worker, iGPU rendering and the placement weights (only one
worker per capability) are not measured.

Before production we knew:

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

A zip with `bundle.json` (`schema_version` 1; versions 2 and 3 are in [Render Bundle](../../docs/architecture/render-bundle.md); version 3 shots may hold stock video clips, which the worker trims, crops, and re-encodes without audio with FFmpeg before the render, `title`, `fps`, 1080x1920, and `scenes` with `narration`, `screen_text`, and `images`) and the image files. `runner/scripts/build_bundle.py` builds it. The narration decides how long each scene lasts; images of a scene share its time and cross-fade; captions follow the voice sentence by sentence: Piper reports the length of each sentence, and inside a sentence the caption advances by text length, in pieces of at most seven words. Piper does not give word timings for this voice (`include_alignments` returns none), so a caption is exact at a sentence boundary and approximate inside a sentence. If the voice reports no usable sentence timing, the captions fall back to text length over the whole scene. The contract does not change: the sentence timing is computed in the worker and is not part of the bundle.

## Untrusted input

Only files that `bundle.json` names are read, images are written under generated names, sizes and counts are bounded, and nothing from a bundle is executed. SVG images are drawn by the browser as images, so their scripts do not run, and the worker's network has no route outside.

## Not done yet

Captions timed per word (sentence timing is done), pictures that change at a chosen sentence instead of sharing the scene's time evenly, and measurements on the target host. A separate TTS task is only a proposal: keep Piper inside `media.render` for MVP unless target-host profiling or audio-reuse requirements justify another worker ([#159](https://github.com/udienz/video-engines/issues/159), [decision proposal](../../docs/decisions/mvp-tts-in-render-worker.md)). HyperFrames is implemented but off by default; its optional `WITH_HYPERFRAMES=1` image builds and renders outside CI, and target-host measurement remains open (#175). It draws the declarative `compose@1`/`compose@2` shots from the same scene module Remotion uses (`remotion/src/shared/scene-3d.js`, frozen by `src/shared/scene-3d.golden.json`), a `model` object from the bundle's verified GLB through three's own loader, `scene-deck@1` as SVG moved by `remotion/src/shared/scene-deck.js`, `story-run@1` and `story-run-2.5d@1` from `remotion/src/shared/scene-story.js` (a three landscape under an SVG overlay, and the all-SVG `Toba` scene), and bundle v3 clips by seeking the MP4 the worker prepared (last frame held), and the 21-template 3D catalogue from `remotion/src/shared/scene-3d-catalogue.js` (the manifests, the parameters each shot resolves to, and the tree of meshes, instances and models every template draws), held against the components themselves by `scene-3d-catalogue.golden.json`; its frames are drawn with the tone mapping the Remotion renderer gets from `@react-three/fiber` and have been compared to Remotion stills pixel by pixel for the eighteen templates that need no GLB. The bundle format is in [Render Bundle](../../docs/architecture/render-bundle.md).

## Timeline metadata

The output's provenance carries `timeline`: for every scene its `start_seconds` and `end_seconds` on the video clock, and, when the voice reports per-sentence timing (Libra does), each sentence with its own `start_seconds` and `end_seconds`. The values are recorded from the synthesis, not estimated afterwards, so the dashboard can show them directly. Times are rounded to whole frames.
