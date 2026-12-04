# Render Bundle

- Status: Implemented, contract `render.bundle` version 1, for issue [#158](https://github.com/udienz/video-engines/issues/158)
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

## Known gaps

Captions are timed per sentence by the voice and by text length inside a sentence, not per word; pictures of a scene still share its time evenly, so a picture can lag the sentence about it. Fixing that needs a field that ties a picture to a sentence, which is a bundle change ([#160](https://github.com/udienz/video-engines/issues/160)). A whole bundle has not been rendered at 1080x1920 on the target host.
