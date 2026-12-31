# Local render tools

Shot renderers that read a `plan.json` written by the editorial skill `/video` (`make_plan.py`, in the frozen editorial repository and not part of this one). They are a local tool, not the `media.render` worker: the worker reads a `render.bundle` and gets its voice from the Libra worker (see the [render worker](../README.md)). Here the voice is already made, and the renderer only draws scenes to video-only MP4s that the skill muxes with the voice.

| Folder | What it is |
|---|---|
| `remotion/` | Remotion project: `render.mjs` renders each scene of a plan to `<id>-<hash>.mp4`, skipping scenes whose hash is already in the shots folder |
| `hyperframes/` | HyperFrames renderer for the same plan (2D scenes only) |
| `shared/` | `frame-state.js`, the one function both renderers call to decide what is on screen at a frame |
| `docker/` | [Run either renderer in a container](docker/README.md), so the host needs only Docker |

## 3D scenes

A scene in `plan.json` may carry `shots` (written by `make_plan.py` from `video.visual_plan`, shots whose `animation_brief.render.mode` is `3d`). Remotion draws them with Three.js through react-three-fiber:

- Templates are in `remotion/src/three/templates/<id>/`: `template.json` (manifest: parameters with ranges, camera default, duration limits) and `index.tsx`. The reviewed catalogue includes `phone_mockup@1`, `city_blocks@1`, `wave_field@1`, `orbit_object@1`, `exploded_assembly@1`, `phyllotaxis@1` (leaves or seeds placed one by one around a stem at a fixed angle, 137.5 degrees by default; label `konseptual`), and `solar_system@1` (schematic Sun–Earth orbit, delayed signal, and tangent path; not to scale). The manifests are a copy of the canonical catalogue in `udienz/video-editorial` (`templates/scene-3d/`); `SHA256SUMS` next to them is checked by the Node test, so change both repos together.
- A shot names `template@version`, `params`, a `camera`, a `seed`, and an `area` (`full` frame or the `image` box). The adapter refuses unknown or out-of-range parameters and an unknown template, and stops the render when a probe frame comes out black.
- Everything drawn is a pure function of the frame number, the parameters, and the seed. Templates must not use `Math.random`, `Date.now`, `performance.now`, or `useFrame`; a test checks it.
- HyperFrames refuses plans with 3D shots (`renderer_unsupported`).
- `render.mjs` uses `--gl swangle` (software WebGL) automatically for plans with shots. In the headless Chrome tried so far, `angle` and `swiftshader` could not create a WebGL context; the other renderer setting stays `angle`. Override with `--gl`.

## Tests

```bash
make test-local-render      # Node 22 or newer; runs npm ci in remotion/ first, then the frame-state and 3D template tests
```

Not run by CI yet. Rendering a real scene needs Chrome (`--browser PATH` or the Docker image) and is not part of the tests.

## Evidence

One 4-core machine without GPU: a 10 s scene (300 frames, 1080x1920, 30 fps) of the `orbit_object` template rendered in 69.7 s, H.264 yuv420p; two 5 s scenes rendered twice gave identical frame hashes. Not measured on the target host.

## Timun Mas development preview

The standalone Chase composition draws original SVG characters over a Three.js forest.
A moving perspective camera follows the chase. The composition exercises the local
renderer only. It does not register a production template or change the bundle contract.

The production animation worker now also supports `story-run-2.5d@1` in schema
version 5 bundles. It reuses the same SVG character component, one shot per
scene, with explicit environment and per-sentence actor-action parameters. Its
character source is checked by `src/prototype/SHA256SUMS`. The old
`timun-mas-chase@1` single-scene format remains a development preview.

For explanatory scenes without a fixed story cast, `scene-deck@1` uses a
bounded set of SVG shapes, labels, diagram layers, arrows, and sentence-boundary
tweens. The worker checks the parameters before Remotion receives them; bundle
text is rendered as text and cannot provide markup, CSS, fonts, or external
assets. The template component must match `src/prototype/SHA256SUMS` before the
animation capability advertises it.

From the remotion directory, with dependencies installed and CHROME pointing to the
headless shell, choose an empty output directory outside Git.

```sh
out=$(mktemp -d)
node_modules/.bin/remotion render src/prototype/Chase.tsx Chase "$out/chase.mp4" \
  --browser-executable="$CHROME" --gl=swangle --concurrency=1 --crf=18
python3 src/prototype/score.py "$out/score.wav"
ffmpeg -i "$out/chase.mp4" -i "$out/score.wav" -map 0:v -map 1:a \
  -c:v copy -c:a aac -movflags faststart "$out/preview.mp4"
```

Check the running cycle, backward glance near 3 seconds, reach at 5.7 seconds
and raised pouch after 6.6 seconds. The preview is ten seconds at 360×640 and
30 fps. The soundtrack contains original synthesized music and footsteps.

## Adapter preview

The integration experiment uses the local Remotion dependencies above, its headless shell,
FFmpeg, the Python development workspace with the render worker voice extra and an
Indonesian Piper model. Use a scratch directory outside both repositories. Generate
score.wav as above. In the editorial checkout run the following with its Python environment.

```sh
python scripts/chase_preview.py "$out" --score "$out/score.wav"
```

From the Engines root, set VOICE to the local model path. This example reuses the test
store and task context, so no gateway, dispatch, production credentials or upload is involved.
The output inspector and the renderer are real. For another attempt use a fresh directory.

```sh
PYTHONPATH=tests/unit python - "$out" "$VOICE" <<'PY'
import json, shutil, sys
from pathlib import Path
from test_render_adapter import BASE, context
from ve_contracts.narration import text_sha256
from ve_worker import WorkerSettings
from ve_worker_render import audio_archive, narration, piper_voice
from ve_worker_render.adapter import RenderAdapter, RenderSettings

d, voice = map(Path, sys.argv[1:])
scene = narration.parse_script((d / "narration.json").read_bytes())["scenes"][0]
wav = d / "voice.wav"
times = piper_voice.piper(voice)(scene["narration"], wav)
archive = d / "narration.zip"
audio_archive.write_archive(archive, {"engine": "piper", "model": voice.stem}, [{
    "id": scene["id"], "wav": wav, "text_sha256": text_sha256(scene["narration"]),
    "sentence_seconds": times,
}])
task = context(d, d / "chase.zip", {"scale": 1 / 3}, narration=archive)
settings = WorkerSettings(storage_dir=d, scratch_dir=d, **BASE)
local = RenderSettings(node_modules=Path("workers/render/local/remotion/node_modules").resolve())
video = RenderAdapter(settings, local, allow_chase_preview=True).execute(task)["video"]
shutil.copy(video.path, d / "preview.mp4")
(d / "provenance.json").write_text(json.dumps(video.provenance))
PY
```

### Chase output resolution

In the adapter example, set the task scale to 1/3, 2/3 or 1 for 360×640,
720×1280 or 1080×1920. Use a fresh task directory for each run. The scene uses
a 360×640 layout. The adapter supplies the output scale to the composition,
which sets the Three.js pixel ratio to three times that scale. The canvas
checks its WebGL drawing buffer at creation and stops on a mismatch larger
than one pixel. The standalone composition keeps its original preview size.

Dell development measurements on 2026-12-13 used the same 289-frame chase,
Piper WAV, four sentence cues and score. Runs were sequential with software
WebGL, one renderer, two CPU cores and a 4 GiB memory limit. The timer covered
the local adapter harness, including staging, rendering, encoding and mixing.
It excluded voice and score generation. The process monitor sampled completion
and scratch usage every two seconds. Each row represents one run.

| Output | Wall time | CPU time | Scope peak RAM | Sampled directory peak | MP4 bytes |
|---|---:|---:|---:|---:|---:|
| 720×1280 | 91 s | 169.0 s | 1.09 GiB | 58,160 KiB | 3,457,793 |
| 1080×1920 | 149 s | 282.5 s | 1.47 GiB | 60,236 KiB | 5,388,535 |

Both files decoded with H.264 video and AAC audio. The timeline matched
the 360×640 reference. These measurements cover one development template.
They do not establish throughput for a full episode or production workers.

## Procedural shots

These WebGL scenes use the existing frame clock, camera, color and background controls. Each accepts 2 to 20 seconds. The implementations use local geometry and require no remote media.

- `phone_mockup@1` rotates a handset with a synthetic display. Set `turns` from 0 to 2. Inspired by the [Remotion starter](https://github.com/remotion-dev/template-three/tree/3c7181e).
- `city_blocks@1` raises 49 buildings in one instanced mesh. Set `floors` from 3 to 12 and reuse the shot seed for the same skyline. Inspired by the [pmndrs city generator](https://github.com/pmndrs/react-three-examples/tree/b3fb717/src/examples/scene/generator-city).
- `wave_field@1` moves 625 instanced markers along two sine waves. Set `cycles` from 1 to 5. Inspired by [Three.js point waves](https://github.com/mrdoob/three.js/blob/d849e5c/examples/webgl_points_waves.html).
