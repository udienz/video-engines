# Local render tools

Shot renderers that read a `plan.json` written by the editorial skill `/video` (`make_plan.py` in `udienz/video-editorial`). They are a local tool, not the `media.render` worker: the worker reads a `render.bundle` and runs Piper itself (see the [render worker](../README.md)). Here the voice is already made, and the renderer only draws scenes to video-only MP4s that the skill muxes with the voice.

| Folder | What it is |
|---|---|
| `remotion/` | Remotion project: `render.mjs` renders each scene of a plan to `<id>-<hash>.mp4`, skipping scenes whose hash is already in the shots folder |
| `hyperframes/` | HyperFrames renderer for the same plan (2D scenes only) |
| `shared/` | `frame-state.js`, the one function both renderers call to decide what is on screen at a frame |
| `docker/` | [Run either renderer in a container](docker/README.md), so the host needs only Docker |

## 3D scenes

A scene in `plan.json` may carry `shots` (written by `make_plan.py` from `video.visual_plan`, shots whose `animation_brief.render.mode` is `3d`). Remotion draws them with Three.js through react-three-fiber:

- Templates are in `remotion/src/three/templates/<id>/`: `template.json` (manifest: parameters with ranges, camera default, duration limits) and `index.tsx`. Three exist: `orbit_object@1`, `exploded_assembly@1`, and `phyllotaxis@1` (leaves or seeds placed one by one around a stem at a fixed angle, 137.5 degrees by default; label `konseptual`). The manifests are a copy of the canonical catalogue in `udienz/video-editorial` (`templates/scene-3d/`); `SHA256SUMS` next to them is checked by the Node test, so change both repos together.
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
