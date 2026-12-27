---
name: video-write
description: >
  Makes one video from a topic or brief through Video Studio with as little
  process as possible: short research, script, storyboard, pictures, one light
  QA. Use when the user asks to make a new video from
  scratch ("buat video tentang ...", "make a video about ...", "/video write").
  Not for revising an existing video (video-rewrite), splitting or joining videos
  (video-repurpose), or a single stage.
user-invocable: true
argument-hint: "<topic or brief> [--landscape]"
---

# Video Write

The goal is a video delivered to Video Engines. We decided on 2026-12-10 to keep this short.

**Outside a Studio task** (no `.studio/task.json`), do not write any file: make a Studio request
as the router says ("Where a Video lives") and stop. Everything below is for a Studio task.

## Do not

- Read `docs/decisions/`, handoff notes of other work, or architecture documents.
- Spawn agents, ask for a second opinion, score anything, or run a second review round.
- Write a Concept, Story Treatment, Research Package, or claim ledger. Use them if they exist.
- Render or make a production voice here. Video Engines speaks (Libra) and renders.
- Fix pipeline code in the middle of a video. Report the broken step and stop.

## Steps

Do all of them in the main session. Defaults: vertical 1080x1920, 30 fps, 60 to
180 seconds, `id-ID`. The task prompt is `prompts/studio-develop.md`.

1. **Material.** Start from what the workspace already has (Topic, research, notes,
   `original-input.md`). Research only what is missing for the script, with
   `python3 scripts/find_facts.py` and everything in one call. Keep one source URL per
   factual claim in a "Sumber" list in `deliverable.md`. Drop a claim you cannot support
   quickly. When `facts` in `.studio/task.json` is `given`, the owner's own statements need
   no check and no source (`prompts/studio-develop.md`, step 2).
2. **Files.** A new Topic only when none fits (with `taxonomy`). Then
   `python3 scripts/video_manifest.py new-family ...` and `new-video ...`.
3. **Script** (required). `deliverable.md` with each scene's narration quoted as
   `“...”`, and `topic_id` in its front matter.
4. **Storyboard** (required). `storyboard.md`, one table row per scene:
   `| S1 | what the viewer sees | on-screen text |`.
5. **Pictures.** A photo, an AI picture or a finished 3D model for every scene, never shapes
   drawn with code (rules in the conventions, "Pictures"). List each file in `assets/ASSET-MANIFEST.md`
   with size and SHA-256.
6. **Scenes and handoff.** `scenes.json` (narration identical to the script,
   `publish` block with sources and credits; see `video-scene`) and `handoff.md`.
7. **QA, once, light** (required). Look at every picture. Fix only what is
   plainly wrong: a false statement, a picture that contradicts the narration,
   unreadable or clipped text, a missing credit. Then write
   `videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md`:

   ```
   - **Decision ID:** QA-<video_id>-r<revision>
   - **Tanggal:** YYYY-MM-DD
   - **QA:** PASS
   ```

   followed by one line per thing fixed or left open.
8. **Check.** `python3 scripts/evaluate_gates.py '<video_id>'`.
9. **End.** Write `.studio/result.json` (`{"outcome": "done", "reason": "..."}`). The runner
   sends the files to Studio; publishing still needs the owner's approval in the dashboard.

## Studio rules

- No branches, commits, pull requests, `gh`, or `send_handoff.py`.
- `original-input.md` is the owner's input. Never change it. For `input_type = raw_script` keep
  its wording and facts; change only what the narration needs.
- **Never build a picture from shapes**, in any visual style: no `compose`, `scene_deck`,
  scene templates, diagrams drawn with code or stick figures. Movement is not a shape: when the
  narration explains something that moves, give that `vector` or `model` scene a
  `visual.choreography` as the prompt describes, and the engine animates the approved asset. Choose `visual.type` per scene
  (`photo`, `model`, `render`, `vector` or `ai_image`) as `prompts/studio-develop.md` describes. A
  mechanism is one real mechanism, checked in a source, and the same in the narration, the
  `picture` and `visual-requirements.json`. Fill the `photo` scenes with
  `scripts/scene_photos.py` (`search`, look, `choose`), then run
  `python3 scripts/scene_images.py videos/<video_id>` for all the others.
  Leave rendering to Engines.
- Use the preset for format, size and fps. Honor the task language and explicit
  `overrides.target_duration_seconds` when supplied, otherwise use preset defaults.
- Create exactly one new Video and one new Family. Scene IDs are `S1`, `S2`, and so on, unique
  in `scenes.json` (`schemas/scenes.v1.schema.json`).
- Write `needs_human` only for an unsourced core claim, unsafe input, or a policy violation.
