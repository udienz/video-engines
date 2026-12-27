---
name: video-scene-visual
description: >
  Makes new picture options for one scene of a Studio video, without replacing the picture in use.
  Runs only inside a Video Studio `scene_visual` task. Use when `.studio/task.json` has
  `kind: scene_visual`. Not for making a whole video (video-write) or revising a script (video-rewrite).
user-invocable: false
---

# Video Scene Visual

Read `${CLAUDE_SKILL_DIR}/../video/references/konvensi.md` first; it applies here.

## Studio mode

Active when `.studio/task.json` has `kind: scene_visual`. The task prompt is
`prompts/studio-scene_visual.md`. Skip branches, commits, pull requests, and sending: a runner
collects the files.

1. Read `input.visual_brief`, `input.strategy`, and `input.notes` from the task, the scene's narration
   in `scenes.json`, and the manifest row of the picture in use (its factuality class and role).
2. Pick the source by strategy:
   - `footage_evidence`, `archival_image`, `data_viz`: do not invent anything. Use
     `scripts/discover_footage.py` for real material (for `data_viz`, a published chart or a photo
     of the subject). Use `needs_human` only for an unsourced core claim, unsafe input, or a
     policy violation.
   - Never build a picture from shapes: no `compose`, `scene_deck`, templates, or diagrams and
     charts drawn with code, in any visual style. Movement is not a shape: a scene whose `visual` has a
     `choreography` moves its approved drawing or model by itself, so a candidate here is always a
     still picture that can stand in for it. A finished 3D model file (GLB) is no such shape:
     the engine places it for a scene whose `visual.type` is `model`.
   - `footage_illustrative`, `animation_*`, `motion_graphic`, `still_image`: an AI image is the
     first choice, at most three options because it uses quota. `scripts/generate_image.py` writes
     next to a manifest and edits it, so give it a scratch one outside the content folders:
     `mkdir -p .studio/scratch && printf '| AST | File |\n|---|---|\n' > .studio/scratch/ASSET-MANIFEST.md`,
     run it with `--manifest .studio/scratch/ASSET-MANIFEST.md --scene <scene_id> --name <name>`,
     then copy `.studio/scratch/ai-<name>.jpg` into the candidates folder. Never present an AI
     image as evidence.
3. Write each option as `videos/<video_id>/assets/candidates/<scene_id>/<name>.<ext>`: a plain file
   name, PNG, JPEG, or WebP only. Do not edit `ASSET-MANIFEST.md`: choosing an option in the
   dashboard updates it. The API records the brief and notes of the task on each option, and the
   model and prompt of an AI image from the line `generate_image.py` appends to
   `.studio/image-provenance.jsonl` (keep the file unchanged when you copy it, so its SHA-256 matches).
4. Respect `input.notes` (for example "brighter", "no hands"), and keep the options visibly
   different from each other and from the picture in use.
5. Write `.studio/result.json`.

Do not write anything outside the candidates folder. The runner rejects the whole task if you do.
