# Renderer capabilities

Remotion and HyperFrames are both first-class render backends. They differ in what they draw and in
how they draw it; neither is a reduced mode, and neither has to reproduce the other feature for
feature ([decision](../decisions/renderer-capability-selection.md)). What a Studio package may ask for is decided from the
capability each deployed worker advertises, not from a hardcoded menu.

Status: implemented and verified in the Visual Lab on 2026-12-19 with image
`worker-render:e2-capability7-20261219` (`WITH_HYPERFRAMES=1 WITH_LIBRA=1`). Every feature family
was rendered by both backends from the same representative fixture (8 fixtures plus one scale
variant each, all exit 0) and the pictures were inspected, so the evidence column names the run,
not a promise.

## Advertised features

| Feature | Remotion | HyperFrames | Evidence |
|---|---|---|---|
| `2d`, `captions`, `transitions`, `landscape`, `scale` | yes | yes | E2-03a: `a1-clip-portrait` (portrait) and `a2-landscape` at 1.0 and at 0.5 in both backends, 1080x1920 H.264 + 48 kHz stereo AAC; 168 frames, cues from the shared module |
| `clips` (footage) | yes | yes | E2-03a: `a1-clip-portrait` rendered by both; HyperFrames copies the clip beside the page |
| `scene-deck@1` | yes | yes | E2-03b: `b3-deck` in both backends; the amber and cyan regions cover the same frames as Remotion's, so the page now puts the deck on the same full-frame 3x stage |
| `story-run@1`, `story-run-2.5d@1` | yes | yes | E2-03b: `b1-story` and `b2-story-25d` drawn by the page (sky, sand and green regions present); `scene-story.golden.json` keeps the states |
| `compose@1`, `compose@2` | yes | yes | E2-03c: `c1-compose1` and `c3-model` in both backends; shared `scene-3d.js` semantics + `scene-3d.golden.json` |
| `humanoid-rig` (a `figure` with a skeleton) | yes | yes when the image carries three's `GLTFLoader` | [Humanoid Low Poly v1](../../assets/humanoid/README.md): the same 420-frame bundle in both backends, SSIM 0.985. The server hands out models only when every live render worker advertises it |
| `3d-templates` (20 GLB-free catalogue templates) | yes | yes | E2-03c: `c2-catalogue` (`orbit_object@1`) in both backends; the 36/36 cropped-frame evidence stays in PR #466 / `61bffd5` |
| `glb` (dotted template with a model) | yes | yes when the image carries three's `GLTFLoader` | E2-03c: `c3-model` (`model_showcase@1`) in both backends; `models_available()`, templates `model_showcase@1`, `scale_comparison@1` |
| `animation-templates` (version 5 animation story) | yes | yes when the page carries the story modules | Remotion draws it in its own composition; the page draws the version 5 story, deck and compose shots it advertises itself (E2-03b: `b1-story`, `b2-story-25d`, `b3-deck` and the Scheduler journeys below), so `features()` advertises it beside `story-run@1` once the story modules are in the image (`test_render_hyperframes.py`) |

The registry is the worker's own (`hyperframes.features()`, `REMOTION_FEATURES`), so this table cannot
drift from the deployment: `GET /v1/owner/studio/renderers` and the Settings panel show the merged
advertisement of the live workers, and `worker_capability` keeps the raw rows.

## Selection

| Setting `studio.render.renderer` | Behaviour |
|---|---|
| `auto` | the worker picks the first enabled backend, in `VE_RENDER_RENDERERS` order, that draws every feature the bundle needs (`required_features`); provenance records `renderer_requested: auto` and `renderer_choice` |
| `remotion` | that backend, or `render.renderer_unavailable` when the worker does not offer it |
| `hyperframes` | that backend, or `render.capability_gap` with the missing features named |

The builder writes the request as asked and never refuses a backend it cannot see: the page draws
the story, deck and compose templates it advertises, so a template it does not carry is named at
render (`render.capability_gap`) instead of being refused while the package is built.

Verification in the Scheduler (same image, lab): `hyperframes` explicit and `auto` resolved from
the advertisement, `remotion` explicit, all `awaiting_approval` with `qc: passed` and
`publication: none`; `renderer_requested` is recorded beside the backend that drew the video.

## Differences that are expected

- Text rendering: hinting differs by a pixel or two; the frozen parity fixture agrees at 26–27 dB
  PSNR instead of exactly. Captions, cues and cut points come from the same shared module.
- Audio: both backends write 48 kHz stereo AAC (`-ar 48000 -ac 2 -b:a 128k`), so a published video
  does not depend on which one drew it.
- Scale: a scaled render is the same page at a smaller declared size; the picture is a zoom, not a
  crop, and the inspector accepts the size it asks for.
- Resource use on the target host (measured 2026-12-12, one bundle): HyperFrames 311 s and 1.3 GB
  against Remotion 265 s and 2.3 GB at 6 CPUs. Neither is a reason to prefer one in general.
- People with a rigged model (measured 2026-12-23, one 14 s bundle at full size): 50 s of CPU against 39 s for the
  built-in figures in HyperFrames, 51 s against 45 s in Remotion; the largest process used the same memory. An 886-frame HyperFrames
  story at full size peaks at 0.9 GB. A bundle holds at most twelve models and a scene eight figures.
- 3D: the page draws compose@1/compose@2 and the catalogue from the same validated scene semantics;
  a template whose runtime the image does not carry is a named gap, never a silently different
  picture.
