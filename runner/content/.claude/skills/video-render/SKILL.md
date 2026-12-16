---
name: video-render
description: >
  Final render of a video project to H.264/AAC MP4 with Remotion or
  HyperFrames, only when every gate is green, then builds the intake package.
  Use when the user asks for the final render or export ("/video render",
  "render videonya"). Not for a quick draft or for publishing a video.
user-invocable: true
argument-hint: "<project> [--engine remotion|hyperframes]"
---

# Video Render

Use inherited conventions when `shared_conventions_loaded: true`;
otherwise read only the convention sections relevant to render.

## Run

```bash
VE_ENGINES_DIR='<checkout of video-engines>' python3 "${CLAUDE_SKILL_DIR}/scripts/render.py" '<X.scenes.json>' \
  --handoff '<PH-ID>' --editorial-root '<this repository>' --narration '<audio.narration zip from Video Engines>' \
  [--engine hyperframes|remotion] [--only S1,S2]
```

Use the Python of the video-audio setup (`work/venv`). The script does the steps below and prints each one:

1. **Gate.** Refuses (exit 3) unless `evaluate_gates.py` returns `AUTO_ACCEPT`. It
   judges no content.
2. **Voice.** Never speaks for production. With `--narration` it unpacks the `audio.narration`
   artifact that Video Engines made (`video-audio` `import-narration`), then `align`s on those
   same WAVs. A saved voice whose per-scene text hashes still match the scenes file is reused, so
   a change of pictures, layout, or captions never speaks again. `--local-draft` speaks a draft
   voice here instead (F5; `--voice-engine piper` is the last-resort fallback, only when named);
   a master made from it is refused by `send_handoff.py --master`.
3. **Plan.** `video-scene/scripts/make_plan.py` builds `plan/plan.json`, the joined
   voice, and the assets. Both engines read only this file.
4. **Shots.** One scene at a time, one render at a time, two workers. A scene whose
   shot file (named by its hash) exists is skipped, so after an edit only the
   changed scenes render again. `--only` renders just those scenes and stops.
5. **Join.** ffmpeg joins the shots without re-encoding the picture, adds the voice
   as AAC 48 kHz, normalized to -14 LUFS with a -1.5 dBTP ceiling.
6. **QA.** Runs `video-qa/scripts/qa.py` with the handoff's expectations and writes
   `qa/report.json` and `qa/contact-sheet.png`. Exit code 1 if it has a FAIL.

Output: `<work>/<engine>/master.mp4`, with `<work>` = `$VE_EDITORIAL_WORK` (else `<repository>/work`)`/<DELIVERABLE-ID>/r<revision>/`.
Then `video-package`.

## Engines

| | HyperFrames (default) | Remotion |
|---|---|---|
| Adapter | `workers/render/local/hyperframes/` (`render_shots.py`, `template.html`) | `workers/render/local/remotion/` (`render.mjs`, `src/`) |
| Pinned | `hyperframes@0.10.11` via npx | `remotion` 4.0.547 (`npm ci` on first use) |
| Scene look | `workers/render/local/shared/frame-state.js`, the same for both | same |

Set `VE_RENDER_DOCKER=1` to run both in the render container instead of on the host
(`workers/render/local/docker/` in video-engines): the host then needs only Docker, not Node or
Chromium. Output is bit-identical to the host render on the one deliverable checked.

Choose Remotion when the plan has 3D shots (`shots` in `plan.json`, written by `make_plan.py` from
`video.visual_plan` shots whose `animation_brief.render.mode` is `3d`; supported templates include
`orbit_object@1`, `exploded_assembly@1`, `phyllotaxis@1`, and `solar_system@1`); HyperFrames refuses them with
`renderer_unsupported`. Remotion picks software WebGL (`--gl swangle`) for those plans. Otherwise use the default. The look of a scene is
`TEMPLATE` in `make_plan.py` (`scene-2d-1`): bump it when the look changes so cached
shots are redone.

## Build status

Built and run on `DEL-FRACTAL-001-002` (see the numbers in section 10 of the design
document). Four 3D scene templates are available; `solar_system@1` was bundled and rendered for visual inspection on Dell's production worker. Landscape layouts checked by eye (the layout is
computed for 1920x1080 but never rendered), and the effect proof. Nothing was timed on
the 2-core machine, so its speed is unknown.
