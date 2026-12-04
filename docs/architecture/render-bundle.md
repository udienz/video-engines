# Render Bundle

- Status: Implemented, contract `render.bundle` version 1, for issue [#158](https://github.com/udienz/video-engines/issues/158). A second renderer is proposed below ([#175](https://github.com/udienz/video-engines/issues/175))
- Code: [`ve_worker_render.bundle`](../../workers/render/src/ve_worker_render/bundle.py) (consumer), `scripts/build_bundle.py` in `udienz/video-editorial` (producer)
- Tests: [`tests/unit/test_render_bundle.py`](../../tests/unit/test_render_bundle.py)
- Related: [Editorial Intake](editorial-intake.md), [Workflow Instance Asset Inputs](workflow-instance-assets.md), [render worker](../../workers/render/README.md)

The engine renders inside the platform (decision of 2026-12-03). A package for rendering therefore carries what the renderer needs, not a finished video. All of it travels as one asset, so a workflow reads one input and never has to match several assets of a package.

## Why one bundle

We chose one `render.bundle` asset over several separate assets (script, scene plan, one asset per picture) because the pieces only make sense together: a scene's narration, its on-screen text, and its pictures are one unit, and the producer already knows which pictures belong to which scene. One asset means one checksum, one `artifact_type`, one workflow input (`render-bundle`, selected by role `render-bundle` in [`production-render`](../../config/workflows/production-render.json)), and one place to bound size. A new kind of input becomes a new bundle version, not a new workflow input.

## Format

A zip file with `bundle.json` at the top and the image files it names.

| Field | Rule |
|---|---|
| `schema_version` | `1`. Any other value is refused |
| `title` | Text, 1 to 1000 characters |
| `fps` | `24`, `25`, or `30` |
| `width`, `height` | `1080` and `1920`. Other sizes are refused until a deliverable needs them |
| `scenes` | 1 to 40 scenes, in play order |
| `scenes[].narration` | Text, 1 to 1000 characters. The voice reads it and decides how long the scene lasts |
| `scenes[].screen_text` | Text, 1 to 1000 characters |
| `scenes[].images` | 1 to 12 paths of files in the zip, ending in `.svg`, `.png`, or `.jpg`. The images share the scene's time and cross-fade |

Fields the renderer does not read (the editorial producer adds `handoff_id`, `revision`, `language`, and a scene `id`) are ignored. They do not change the contract, but a renderer must not depend on them.

## Limits and trust

The bundle is data from outside the platform. Nothing in it is executed.

- Only files named by `scenes[].images` and `bundle.json` are read. Everything else in the zip is ignored.
- Each file is at most 8 MiB.
- Images are written under generated names (`image0.svg`, `image1.png`, ...), never under the path the bundle gives, so a path such as `../x` cannot write outside the working folder. An image used by several scenes is written once.
- SVG images are drawn by the browser as images, so scripts inside them do not run.

Any breach makes the task fail with `render.bundle_invalid`, a fatal error: the same bundle would fail again, so it is not retried.

## Changing the contract

Adding an optional field that the renderer ignores keeps version 1. A change that a version 1 bundle would fail, or that a version 1 renderer would misread (word timings, another canvas size, audio supplied by the producer), needs `schema_version` 2 and a new `contract_version` on the workflow input, and the producer and the renderer must support both until old packages are gone. `video-editorial` builds the bundle, so change both repositories together.

## Choosing the renderer (proposed)

- Status: **Proposed**, not confirmed by us and not implemented. Issue [#175](https://github.com/udienz/video-engines/issues/175)

The `/video` skill in `claude-project` renders with Remotion or HyperFrames ([`heygen-com/hyperframes`](https://github.com/heygen-com/hyperframes), Apache 2.0, pinned there at version 0.10.11). The worker has only Remotion. We decided to bring HyperFrames to the engine as a second renderer. This section proposes how, without changing the contract version.

### Proposal

1. **An optional field `renderer` at the top of `bundle.json`**, with the values `remotion` and `hyperframes`. Without it the value is `remotion`, so every bundle that exists renders as it does today and the contract stays version 1.
2. **An unknown value is refused** as `render.bundle_invalid` (fatal), like any other value outside the contract.
3. **One task, one workflow.** `media.render` and `production-render` do not change. The renderer is data inside the bundle, chosen by the producer; the scheduler does not read it.
4. **The worker declares which renderers it has.** A setting lists the enabled renderers (default: only `remotion`). A bundle that asks for one the worker does not have fails with a new fatal code, `render.renderer_unavailable`. The capability `media.render` is `validated` only when every enabled renderer, the voice file, and Piper are present, so a worker never claims what it cannot do.
5. **What both renderers must guarantee**, so a bundle means the same thing under either:
   - Output: MP4 with H.264 and AAC, 1080x1920 at the bundle's fps, then the same `media.qc` checks.
   - Narration: Piper in the worker, as today. HyperFrames' own voice is not used (it has no Indonesian voice).
   - Captions and scene timing: the same per-sentence cues, computed by the worker and handed to the renderer.
   - Bundle trust: only the files `bundle.json` names are read, images under generated names, no code from the bundle executed, no network route outside the worker.
   - The same bounds: scene count, image count, text length, file size.
6. **The HyperFrames side lives in this repository** under `workers/render`, as its own folder with its own lockfile, ported from the adapter in `claude-project` (`project/video-engines/renderers/hyperframes`), not imported from it. Telemetry is switched off in the image (`DO_NOT_TRACK`).

### What we know

Measured in `claude-project` on one 4-core machine, one real deliverable (6 scenes, 2473 frames at 25 fps, 98.9 s of voice), one render at a time:

| | HyperFrames | Remotion |
|---|---|---|
| Time to render all shots | 110 s (22.5 frames per second) | 176 s (14.1 frames per second) |
| Master | 22.5 MB | 20.4 MB |
| Media QA | PASS 13, WARN 0, FAIL 0 | PASS 13, WARN 0, FAIL 0 |
| Same scene rendered twice | identical frames | identical frames |

The two masters differ by 0.43 on average (worst 0.61) on a 0 to 255 scale over 12 sample frames. These are 2D scenes made of SVG images only.

### What we do not know

- **Memory.** It was not measured for either renderer in that test. In the engine, Remotion was killed at a 1200 MiB limit for one 8 s scene at 1080x1920 and finished with a 1500 MiB limit (#160). HyperFrames also runs Chrome, so its limit has to be measured, not assumed.
- **The target host.** Nothing was measured on a 2-core host or the Dell 5070 that is now the target node, and nothing on a video longer than about 110 s.
- **Determinism across machines.** It was checked for one scene on one machine.
- **3D and landscape scenes.** Not tried with either renderer.

### Measurement before any limit is set

Run both renderers on the same bundle (the FRACTAL-005 bundle is the reference), at 1080x1920, one at a time, on the target host, and record in the [render worker README](../../workers/render/README.md): peak resident memory of the whole process group (browser included), wall time, frames per second, and the output size. Repeat once with a 1 CPU limit. A memory limit and a `max_seconds` default for HyperFrames are set from those numbers, with margin, and not before.

### Alternatives considered

- **A separate task type or capability per renderer.** The scheduler could then place a bundle on a worker that has its renderer, but the renderer would have to be known when the workflow is chosen, and the workflow is fixed by the intake setting. It also doubles the workflow definitions. We keep it as the fallback if we run workers with different renderers.
- **Two workflows (`production-render`, `production-render-hyperframes`).** Puts the choice on the operator's intake setting instead of the producer, which does not fit a package that names its own renderer.
- **HyperFrames only.** Faster in the one test, but it drops the renderer that already runs in the engine and has been measured on the host, and the test was one machine and one deliverable.

### Choices not confirmed

| Choice | Default |
|---|---|
| Who chooses the renderer | The producer, through the bundle field |
| Default when the field is absent | `remotion` |
| Enabled renderers on a worker | Only `remotion` until HyperFrames is measured on the target host |
| Where the HyperFrames adapter lives | In this repository, ported, not imported |

### Documents that change at implementation

The format table above, the render worker README (task parameters, reason codes, settings, measurements), and the status of this section.

## Known gaps

Captions are timed per sentence by the voice and by text length inside a sentence, not per word; pictures of a scene still share its time evenly, so a picture can lag the sentence about it. Fixing that needs a field that ties a picture to a sentence, which is a bundle change ([#160](https://github.com/udienz/video-engines/issues/160)). A whole bundle has not been rendered at 1080x1920 on the target host.
