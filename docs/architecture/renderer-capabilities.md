# Renderer capabilities

Remotion and HyperFrames are both first-class render backends. They differ in what they draw and in
how they draw it; neither is a reduced mode, and neither has to reproduce the other feature for
feature ([decision](../decisions/renderer-capability-selection.md)). What a Studio package may ask for is decided from the
capability each deployed worker advertises, not from a hardcoded menu.

Status: implemented (worker advertisement, `auto` selection, Studio endpoint and panel). The table
below is the advertisement the worker sends; the evidence column says where each feature has been
shown, not where it is guaranteed forever.

## Advertised features

| Feature | Remotion | HyperFrames | Evidence |
|---|---|---|---|
| `2d`, `captions`, `transitions`, `landscape`, `scale` | yes | yes | frozen parity fixture `tests/fixtures/e2-parity`; frames compared at 26–27 dB PSNR (text hinting only) |
| `clips` (footage) | yes | yes | worker unit tests; HyperFrames copies the clip beside the page |
| `scene-deck@1` | yes | yes | `scene-deck.js` shared modules; golden states |
| `story-run@1`, `story-run-2.5d@1` | yes | yes | `scene-story.js` + golden states (`scene-story.golden.json`) |
| `compose@1`, `compose@2` | yes | yes | shared `scene-3d.js` semantics + `scene-3d.golden.json` |
| `3d-templates` (20 GLB-free catalogue templates) | yes | yes | 36/36 identical cropped frames on the host (PR #466 / `61bffd5`) |
| `glb` (dotted template with a model) | yes | yes when the image carries three's `GLTFLoader` | `models_available()`; template `model_showcase@1`, `scale_comparison@1` |
| `animation-templates` (version 5 animation story) | yes | no | the animation composition exists only in the Remotion project; asking HyperFrames for it is refused by name |

The registry is the worker's own (`hyperframes.features()`, `REMOTION_FEATURES`), so this table cannot
drift from the deployment: `GET /v1/owner/studio/renderers` and the Settings panel show the merged
advertisement of the live workers, and `worker_capability` keeps the raw rows.

## Selection

| Setting `studio.render.renderer` | Behaviour |
|---|---|
| `auto` | the worker picks the first enabled backend, in `VE_RENDER_RENDERERS` order, that draws every feature the bundle needs (`required_features`); provenance records `renderer_requested: auto` and `renderer_choice` |
| `remotion` | that backend, or `render.renderer_unavailable` when the worker does not offer it |
| `hyperframes` | that backend, or `render.capability_gap` with the missing features named |

The builder writes the request as asked. It no longer substitutes Remotion behind a HyperFrames
request; the only producer-side refusal is an animation story asked for HyperFrames, because no
version of that composition exists on the page.

## Differences that are expected

- Text rendering: hinting differs by a pixel or two, so frames agree at 26–27 dB PSNR instead of
  exactly. Captions, cues and cut points come from the same shared module.
- Resource use on the target host (measured 2026-12-12, one bundle): HyperFrames 311 s and 1.3 GB
  against Remotion 265 s and 2.3 GB at 6 CPUs. Neither is a reason to prefer one in general.
- 3D: the page draws compose@1/compose@2 and the catalogue from the same validated scene semantics;
  a template whose runtime the image does not carry is a named gap, never a silently different
  picture.
