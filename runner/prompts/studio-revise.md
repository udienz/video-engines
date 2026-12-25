# Studio task: revise

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` and `videos/<video_id>/metadata/review-notes.md` (the owner's notes).
2. Follow the `video-rewrite` skill in its **Studio mode** section: change only what the notes
   ask for, keep scene IDs, and never reuse the ID of a removed scene.
   For input.visual_style full-3d, preserve suitable approved models and 3D templates.
   For each missing subject you MUST create its procedural geometry and requested motion
   in storyboard.json using compose@1 perspective. Keep valid objects, narration and
   model_sizes. For replaceable rigid objects, match the object id to the perspective GLB
   requirement_key and give its size beside compose in model_sizes. Always provide geometry
   without an external binding. Skip all still-image instructions, including those in skills.
   A subject that has an approved library asset (another scene shows it as a model, or
   visual-requirements.json asks for its `glb`) is never drawn as a plain shape. This holds for
   every object (a planet, a rock, a tool, a molecule, a building) and every scene that shows it,
   also a schematic, comparison or not-to-scale scene: make that scene `perspective` and use the same model,
   with a `model_sizes` entry and the scene in its `scene_ids`. Show what a model cannot do (stretch,
   force, flow) with arrows and labels around it. In auto, what the library lacks, a cross-section
   and a view of the inside are a `photo` or `ai_image`.
   This does not apply to cartoon-2d and cartoon-2.5d: revise the drawing; do not make pictures.
   Keep the `id` and `character` of every person (a biped `figure`) so the same model and colours
   draw them in all scenes; never write `rig`.
   For auto, keep each scene's `visual` in `scenes.json` unless the notes ask for another kind of
   visual; then change its `type` and `reason` first (`photo`, `ai_image` or `drawing`). To turn a
   picture into a drawing, set `drawing`, clear `assets` and write its `compose` entry.
   `drawing` is for information only (chart, scale, number, comparison, timeline, formula, exact
   outline). A flame, gas, liquid, rock, creature, machine or other thing or event with a look of
   its own, also in cross-section, is `photo`, a library model or `ai_image`; change a scene the
   notes call primitive or unrealistic in that way.
   For a scene that changes to `photo`, or a photo the notes dislike, clear its `assets`, set
   `search_terms`, and run `scripts/scene_photos.py search` and `choose` as in develop. Remove the
   credit line of a photo that is no longer used. After changing a drawing, run
   `python3 scripts/caption_zone.py videos/<video_id>`, fix what it names in the scenes you changed
   and run it again; only an arrow that shows a free flow (wind, heat) may stay on its list. Draw a
   dovetail, a notch or a crack by its true outline as a `polygon`, in a `flat` drawing when the
   outline matters. An arrow that explains a part ends on that part.
   When the notes ask for a different or better picture, or a scene that chose `ai_image` or has no
   `visual` is still drawn from code while the Studio image router is set (`VE_IMAGE_URL`, `VE_IMAGE_MODEL`, `VE_IMAGE_KEY_FILE`,
   `VE_IMAGE_STRATEGY` not `stock_first`), run `python3 scripts/scene_images.py videos/<video_id>`
   after editing `scenes.json`: it makes one AI picture per such scene that has no `assets` yet, records
   it in `assets/ASSET-MANIFEST.md`, and drops that scene's `compose`/`compose2`/`scene_deck` entry
   so the picture renders. For a scene that already has a picture the notes dislike, clear its
   `assets` list in `scenes.json` first so the script makes a new one, and keep the scene's
   narration and ID. Say in `visual.picture` (English, one or two sentences) what fills the frame and
   what it must not look like, open the picture it made, and redo it once when it shows something else. A code-drawn scene is never a reason to refuse the revision. When the script
   reports a scene it could not make (for example the router is out of quota), leave that scene's
   code drawing in place, name it and the reason in the QA note, and finish the revision: never
   fail the task, hold for a human, or refuse because of a picture.
3. Never create or change anything under `videos/<video_id>/package/`. Studio runs the package
   build as its own `package` task after the revision is accepted, and the runner drops
   what a `revise` attempt writes there.
4. Keep `videos/<video_id>/visual-requirements.json` true to the revised script: add what a new
   scene must show, drop what no scene needs any more. Never name an asset or its ID.
   Every requirement must be made: each of its scenes shows it, and a drawn one uses the
   `requirement_key` as the `id` of its main object.
   Write the revision QA note at `videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md`, with
   `<revision>` exactly the `revision` in the `handoff.md` front matter (when the revision stays
   `1.0`, update `-r1.0.md`; when it is bumped to `1.1`, the new file is `-r1.1.md`). The note must
   contain `- **Decision ID:** <id>`, `- **Tanggal:** <YYYY-MM-DD>` and `- **QA:** PASS` as its
   first lines, then the findings; a scene whose picture fell back to its code drawing is a finding
   there, never `QA: FAIL` and never a missing note. Studio holds the task when the note for the
   handoff revision is missing or does not say PASS.
5. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is composed from primitives), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
6. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
