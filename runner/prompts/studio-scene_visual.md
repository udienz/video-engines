# Studio task: scene_visual

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json`. Its `input` holds `scene_id`, `asset_id`, `visual_brief`, `strategy`, and
   optional owner `notes`. Read the scene in `videos/<video_id>/scenes.json` and the matching row in
   `videos/<video_id>/assets/ASSET-MANIFEST.md`.
2. Pictures only in this task (3D models are placed by the engine): never build a picture from shapes, whatever `storyboard.json`, a skill or the
   notes say. Do not write or revise `compose`, `compose2` or `scene_deck`, and draw no diagram or
   chart with code.
3. Follow the `video-scene-visual` skill and make two or three new image options for this
   one scene. Write them only under `videos/<video_id>/assets/candidates/<scene_id>/`, using plain
   filenames (letters, digits, `.`, `_`, `-`). Do not touch the picture in use, the manifest, or
   `scenes.json`: the owner chooses an image option in the dashboard. Use characters only when the
   narrative needs them.
4. Write `.studio/result.json`: `{"outcome": "done", "reason": "..."}`, or
   `{"outcome": "needs_human", "reason": "<why no honest option exists>"}`; the reason names the
   one-click fix the owner can accept.

If `.studio/task.json` `input.generator` is `"ai"`, generate the image with the AI image router
(`generate_image.py`, `VE_IMAGE_*` settings) instead of searching stock footage.
