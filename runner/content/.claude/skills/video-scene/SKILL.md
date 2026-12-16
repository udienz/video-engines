---
name: video-scene
description: >
  Internal capability, not for the user to call: used by the router and
  video-write to build the scene spec (videos/<video_id>/scenes.json and the
  optional video key) and the scene code for the chosen renderer. Agents must
  not call it.
user-invocable: false
---

# Video Scene

For Science Documentary, read only `Visual direction` in
`${CLAUDE_SKILL_DIR}/../video/references/science-documentary.md`. Read
`Third-party soundbites and archival voices` only when the Deliverable contains
a candidate soundbite. Use the format, aspect ratio, and duration
already declared in the Deliverable; do not infer them again.

Use inherited conventions when `shared_conventions_loaded: true`; otherwise
read only the convention sections relevant to scene planning, assets, and
render inputs.

## Tasks

1. Write `videos/<video_id>/scenes.json` following
   `repos/video-editorial/docs/workflows/berkas-adegan.md`: the required fields
   do not change, 30 fps, size by video type. Extra notes go only in the
   optional `video` key, which never reaches `bundle.json`.
   Also write the `publish` block (`description`, `tags`, `license`,
   `embeddable`, `public_stats_viewable`, `contains_synthetic_media`; see the
   section "Kunci opsional `publish`" in that file). Intake treats all six as
   required. The description uses only claims that are in the narration, lists the
   sources, carries the image credits from the Deliverable Brief, and says
   when the voice is synthetic. Default `license: standard`,
   `embeddable: false`, `public_stats_viewable: true`; set
   `contains_synthetic_media: true` for TTS voice or generated imagery.
2. The narration of each scene must match the quote in the Deliverable Brief
   exactly.
3. Build the render plan with
   `python3 "${CLAUDE_SKILL_DIR}/scripts/make_plan.py" '<X.scenes.json>' --voice-dir '<audio>' --editorial-root '<repos/video-editorial>' --out '<plan>'`.
   It checks each asset against its manifest checksum, refuses a voice made at another
   fps, writes `plan.json` (start frame, frames, images, screen text, caption words in
   frames, a hash per scene), `voice-all.wav`, and `assets/`. Scene code for a renderer
   lives in the video-engines repository (`repos/video-engines/workers/render/local/`); it reads only `plan.json`
   and paints the result of `shared/frame-state.js`.
4. Split a long video by chapter so it can be rendered and resumed per chapter.
5. Plan the shots before building scene code: `python3 repos/video-editorial/scripts/plan_visuals.py '<X.scenes.json>' --profile science|storytelling|documentary [--voice-dir '<audio>'] --write`
   writes `video.visual_plan` (shot kinds, durations, transitions). Run it again with `--voice-dir` once the
   voice exists so boundaries lock to words. Search terms must describe visible subjects, not narration fragments.
   Use `scripts/discover_footage.py` only for Openverse, Wikimedia Commons, NASA, and curated local folders.
   Do not pass `--engine` to that script: it must never resolve an Engine candidate before visual judging.
   Pexels and Pixabay candidates come through the Video Engines footage service and must be acquired with
   `scripts/judge_footage.py candidates` (`VE_INTAKE_URL` and `VE_TOKEN_FILE` are the same as for sending a handoff;
   provider keys remain in the engine dashboard). Keep the query-writing agent separate from the visual judge.
   Providers index mostly English, and the planner's own queries are only
   fragments of the narration ("tidak menjamin bumi"), which return unrelated pictures. So before step 5 give every
   scene a `search_terms` list in the `.scenes.json`: up to 5 short English phrases for what is visible
   ("ocean tides", "earth from space"). `plan_visuals.py` uses them as the queries of that scene's footage shots; a
   scene without them falls back to the narration fragments.
   Engine stock photos and clips are judged before they are used, with no human in the loop: run
   `scripts/judge_footage.py candidates '<X.scenes.json>' --work <dir> --round 0`, call the `video-footage-judge`
   subagent on `<dir>/brief-r0.json`, save the JSON it returns as `<dir>/judgments-r0.json`, then run
   `scripts/judge_footage.py apply '<X.scenes.json>' --work <dir> --round 0 --write`. For each shot under
   `requery`, write different English queries into its `asset.search.queries` and repeat with `--round 1` and
   `--round 2`; the last `apply` replaces what is left with a text card. Every round is recorded in
   `production-handoffs/footage-audit/`. Judge the footage before the handoff gates run, because the handoff
   decision is bound to the exact revision.
   Stock video clips (render bundle version 3, [Render Bundle](https://github.com/udienz/video-engines/blob/main/docs/architecture/render-bundle.md))
   use the same loop with three extra flags: `discover_footage.py --engine --engine-clips --media-dir <dir>`,
   `judge_footage.py candidates ... --clips` (the judge sees three preview frames per clip), and
   `judge_footage.py apply ... --media-dir <dir>`. Then pass the same `--media-dir` to `build_bundle.py` and
   `send_handoff.py`. The clip folder stays outside Git. A clip that is not chosen is replaced by a photo or a
   text card, and a bundle with clips needs a renderer that supports them (Remotion; HyperFrames refuses them).
   No clip has been tested against a live provider yet.
   `scripts/visual_plan.py '<X.scenes.json>'` lists rule violations and metrics.
   The planner and footage tools are optional. The planner output is a draft: give each `UNASSIGNED` claim a source or drop the shot's claim, produce the animation
   shots from `animation_requests`, and fix anything the rules report. The `visual_plan` gate holds the
   handoff until every shot asset is resolved. Design: `repos/video-editorial/docs/architecture/visual-density-rhythm-planner.md`.

## Scene code rules

Every frame is computed from the frame number alone: no `Date.now()`, no
unseeded randomness, no data fetching at render time. Avoid boolean switches;
use interpolation so there is no pop at transitions.

## Build status

Built: the plan builder (5 tests) and the 2D scene type (images with a slow zoom, a headline,
and word-by-word captions) for both renderers. Procedural 3D shots (`animation_brief.render.mode` `3d`: `orbit_object@1`, `exploded_assembly@1`, and `phyllotaxis@1`) are supported by the Video Engines render bundle v6 and Remotion only. The Studio bundle builder carries the template, bounded parameters, optional camera, seed, and narration word range into the bundle; 3D transitions must be zero-duration cuts. The
`plan_visuals.py --three-d off|match|prefer`, default `prefer`: `match` picks a template from `templates/scene-3d/` only when keywords fit; `prefer` also lets a shot with no match or a tie take the template that best fits its whole scene's narration, and turns illustrative shots (`footage_illustrative`, `still_image`) into 3D with the label `konseptual` on the same terms; when neither the shot nor the scene matches a template, the shot stays 2D; evidence, data, and archival shots are never changed; `off` keeps everything 2D). Not built: charts from data. The `video.visual_plan` key is defined (schema, planner, footage discovery, gate) but has only run
on synthetic narration and tests, not on a real deliverable yet; scene code still paints one image
list per scene and does not read shot boundaries.
