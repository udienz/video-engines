# compose@2 render fixtures

Golden scenes that prove `compose@2` draws real pictures: layered 2D, 2.5D depth, a 3D assembly,
and one parameterized template used twice. They are rendered by the real local renderer
(`../remotion/render.mjs`, Remotion, headless Chrome) — no screenshots, no mocks, no picture of a
dashboard.

| File | What it proves |
|---|---|
| `scenes/01-character.json` | a layered character of verified image parts with a named action (`melambai`), beside an approved Visual Lab prop |
| `scenes/02-science.json` | one parameterized science template rendered with two input sets (`Kloroplas`, `Mitokondria`), plus an arrow and a label on top of the sprites |
| `scenes/03-depth.json` | 2.5D: four layers at different depths with a dolly camera, so near and far layers move differently |
| `scenes/04-assembly.json` | 3D: an assembly of primitives with rigid-part articulation (each blade spins about the hub) and an orbit camera |
| `scenes/05-baseline.json` | `compose@1` primitives — the output the `compose@2` scenes are compared with |
| `assets/` | the part images, drawn by `make_assets.py`, and `assets/lab/` with the exact approved bytes of two Visual Lab assets |
| `make_plan.py` | builds `plan.json` and the image files, the way the render worker builds them |
| `bench.py` | renders every scene, measures it, probes the MP4 and writes a contact sheet per scene |
| `make_assets.py` | draws the part images deterministically (only needed when they change) |

An approved Wave C asset is in two of the scenes: `assets/lab/lampion-kertas-f6335373.png`
(Visual Lab `lampion-kertas-f6335373`, version 1, approved) and its SHA-256 is the digest the scene
carries, so a frame can only show those bytes.

## Render and measure

```bash
cd workers/render/local/fixtures/compose2
uv run --locked python make_plan.py --out /tmp/d02          # plan + images only
uv run --locked python bench.py --out /tmp/d02              # + render, probe, contact sheets
```

`bench.py` writes `plan.json`, `assets/<digest>.png`, `shots/<scene>-<hash>.mp4`,
`sheets/<scene>.png` (first, middle and last frame side by side) and `evidence.json`: renderer,
browser, wall time, child CPU time, peak RSS, codec, resolution, fps, frame count, video SHA-256,
the exact scene parameters per shot, and pixel statistics (how much of the frame is drawn, how much
moves between the first and the last frame).

`render.mjs` serves `staticFile()` under `/public` from the plan's own folder, so the images sit in
`<out>/assets/` beside `plan.json`.

## The images

`assets/lab/*.png` are byte-identical copies of approved Visual Lab versions, downloaded from the
lab API; their digests are the ones registered there. The rest are drawn by `make_assets.py` and
committed, so a fixture always renders the same pixels.
