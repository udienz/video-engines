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
5. **Pictures.** Draw diagrams with code, or take an image that fits (rules in
   the conventions, "Pictures"). List each file in `assets/ASSET-MANIFEST.md`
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
- Choose a reviewed template only when it fits every scene. Otherwise write every scene as `compose@1` (see `templates/compose/README.md`): `flat` for cartoon-2d, `layered` for cartoon-2.5d, `perspective` for full-3d. Use characters only when explicitly requested or necessary to the scene's narrative or educational purpose. Never add generic figures, mascots, or human presenters as decoration, filler, or default scale references. For science scenes, depict the actual subject, its mechanism, particles, diagrams, or other relevant objects; keep a deliberately requested character or one that helps explain the subject. For a necessary character, prefer an appropriate approved asset only when the selected scene contract and renderer support it; otherwise use a suitable procedural `figure` for a character outside the fixed cast. Never return `needs_human` because a template, actor, action, environment, or technique is missing; compose it. Never replace requested motion with stills.
  In auto, choose `visual.type` per scene (`photo`, `ai_image` or `drawing`) as
  `prompts/studio-develop.md` describes, and draw every scene that has no `assets`. Fill the `photo`
  scenes with `scripts/scene_photos.py` (`search`, look, `choose`) before any AI picture. When the Studio
  image router is configured (`VE_IMAGE_URL`, `VE_IMAGE_MODEL`, `VE_IMAGE_KEY_FILE`, strategy not
  `stock_first`), run `python3 scripts/scene_images.py videos/<video_id>` after `scenes.json`: it
  fills the scenes that chose `ai_image` or have no `visual`, and drops their drawing. A deliberate
  drawing stays a drawing.
  Preserve the required actions in the storyboard. Leave rendering to Engines.
- Use the preset for format, size and fps. Honor the task language and explicit
  `overrides.target_duration_seconds` when supplied, otherwise use preset defaults.
- Create exactly one new Video and one new Family. Scene IDs are `S1`, `S2`, and so on, unique
  in `scenes.json` (`schemas/scenes.v1.schema.json`).
- Write `needs_human` only for an unsourced core claim, unsafe input, or a policy violation.
