# Studio task: revise

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` and `videos/<video_id>/metadata/review-notes.md` (the owner's notes).
2. Follow the `video-rewrite` skill in its **Studio mode** section: change only what the notes
   ask for, keep scene IDs, and never reuse the ID of a removed scene.
   When the notes ask for a different or better picture, or a scene is drawn from code while the
   Studio image router is configured (`VE_IMAGE_URL` and `VE_IMAGE_MODEL`, `VE_IMAGE_STRATEGY`
   not `stock_first`), replace that scene's picture with one made by
   `scripts/generate_image.py --manifest videos/<video_id>/assets/ASSET-MANIFEST.md --scene
   <scene_id> --name <name> --prompt "<what the scene shows>"`: it writes the file under `assets/`
   and the manifest row, and prints the asset ref to put in that scene's `assets` in `scenes.json`.
   Remove the scene's `compose`/`scene_deck` field from `storyboard.json` so the picture is used,
   and drop `storyboard.json` when no scene is drawn by code any more. Keep the scene's narration
   and ID. A code-drawn scene is never a reason to refuse the revision.
3. Never create or change anything under `videos/<video_id>/package/`. Studio runs the package
   build as its own `package` task after the revision is accepted, and the runner refuses a
   `revise` attempt that writes there (`only a package task writes package files`).
4. Keep `videos/<video_id>/visual-requirements.json` true to the revised script: add what a new
   scene must show, drop what no scene needs any more. Never name an asset or its ID.
5. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is composed from primitives), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
6. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
