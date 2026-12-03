# render

Renders one editorial render bundle into a vertical MP4: Piper narration on the CPU, then Remotion. This is the first part of [M9](../../docs/implementation-roadmap.md#milestone-9-hands-off-production) ([#159](https://github.com/udienz/video-engines/issues/159), [#160](https://github.com/udienz/video-engines/issues/160)).

**Status:** a command line renderer only. It is not yet a worker: no task type, capability, container image, or Gateway integration, so intake cannot start a render yet.

## Run it

```bash
(cd workers/render/remotion && npm install)   # Node 22; Remotion downloads a headless Chrome
pip install piper-tts                          # in a virtualenv
python3 workers/render/render_bundle.py bundle.zip out.mp4 --voice id_ID-news_tts-medium.onnx
```

`--scale 0.3333333333333333` renders a 360x640 draft. The Indonesian voice `id_ID-news_tts-medium` comes from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices); we checked its licence on 2026-11-28. Voice files and `node_modules` are not stored in Git.

Remotion has its own licence terms for companies; read them before using it beyond our own use.

## Bundle

A zip with `bundle.json` (`schema_version` 1, `title`, `fps`, 1080x1920, and `scenes` with `narration`, `screen_text`, and `images`) and the image files. `video-editorial` builds it (`scripts/build_bundle.py`). The narration decides how long each scene lasts; images of a scene share its time and cross-fade; captions follow the narration by text length, not by word timing.

## Untrusted input

Only files that `bundle.json` names are read, images are written under generated names, sizes and counts are bounded, and nothing from a bundle is executed. SVG images are drawn by the browser as images, so their scripts do not run.
