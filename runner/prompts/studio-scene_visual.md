# Studio task: scene_visual

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json`. Its `input` holds `scene_id`, `asset_id`, `visual_brief`, `strategy`, and
   optional owner `notes`. Read the scene in `videos/<video_id>/scenes.json` and the matching row in
   `videos/<video_id>/assets/ASSET-MANIFEST.md`.
   Apply the same default to every visual strategy: Use characters only when explicitly requested or necessary to the scene's narrative or educational purpose. Never add generic figures, mascots, or human presenters as decoration, filler, or default scale references. For science scenes, depict the actual subject, its mechanism, particles, diagrams, or other relevant objects; keep a deliberately requested character or one that helps explain the subject. Draw a necessary person as a biped `figure` with `character` set to `man`, `woman`, `boy` or `girl`: the package step gives it the owner's registered 3D model. Keep one `id` per person across every scene, set `appearance` only when the story names a colour, and never write `rig`. Remove an unrelated character from the requested scene, including any dependent motion references; preserve characters required by the narrative and leave other scenes alone.
2. Read the matching entry in `videos/<video_id>/storyboard.json`. If it has a `compose` field, revise only that value using
   `templates/compose/README.md`. Keep its projection, narration, and all other scenes unchanged.
   For full-3d, preserve suitable models. For any missing subject you MUST create new
   procedural objects and motion in the perspective composition. Do not wait for a model
   or replace 3D geometry with an image. Keep model_sizes aligned with the object ids.
   Never draw a subject as a plain shape when another scene shows it as a library model.
   If it has a `scene_deck` field,
   create or revise a declarative visual spec for that scene and edit only that entry's `scene_deck`
   value in `storyboard.json`. Keep the narration and every other scene unchanged. The spec has only
   `background` (`#RRGGBB`), `camera` (`{"move":"static|pan-left|pan-right|zoom-in|zoom-out"}`), and
   `elements` (1 to 40 objects on a 360×640 canvas). Each element has `id`, `type`, `x`, `y`,
   `width`, and `height`; type is `rect`, `circle`, `ellipse`, `line`, `arrow`, `label`, `layer`, or
   `flow`. Use hex paint values, plain text, and optional sentence-boundary `tween` only. Do not use
   markup, CSS, external assets, arbitrary fonts, scripts, or URLs. The package builder and worker
   validate the contract before rendering.
3. Otherwise, follow the `video-scene-visual` skill and make two or three new image options for this
   one scene. Write them only under `videos/<video_id>/assets/candidates/<scene_id>/`, using plain
   filenames (letters, digits, `.`, `_`, `-`). Do not touch the picture in use, the manifest, or
   `scenes.json`: the owner chooses an image option in the dashboard.
4. Write `.studio/result.json`: `{"outcome": "done", "reason": "..."}`, or
   `{"outcome": "needs_human", "reason": "<why no honest option exists>"}`, but only after a
   subject drawn from code (a compose scene or a procedural diagram) was tried and cannot show the
   subject honestly; the reason names the one-click fix the owner can accept.

When using the image-option path, if `.studio/task.json` `input.generator` is `"ai"`, generate
the image with the AI image router (`generate_image.py`, `VE_IMAGE_*` settings) instead of searching
stock footage. Keep `compose` and `scene_deck` revisions declarative.
