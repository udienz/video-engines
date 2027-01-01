# Studio task: revise

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` and `videos/<video_id>/metadata/review-notes.md` (the owner's notes).
2. Follow the `video-rewrite` skill in its **Studio mode** section: change only what the notes
   ask for, keep scene IDs, and never reuse the ID of a removed scene.
   PICTURES AND 3D MODELS, in every style, and over anything a skill or the notes say: never
   build a picture from shapes. No `compose`, `compose2`, `scene_deck`, scene templates, diagrams,
   charts, icons or stick figures, and no image file you draw with code. Movement is not a shape: a `vector` or
   `model` scene may have a `visual.choreography`, written as in `prompts/studio-develop.md`; keep its
   `cue` and `until` equal to the narration you leave behind, and add or change beats when the notes ask
   for movement. Keep each scene's
   `visual` in `scenes.json` (`photo`, `ai_image`, `model`, `render` or `vector`) unless the notes ask for another kind; a
   scene that still says `drawing` becomes `ai_image`.
   `model` shows one rigid object as a finished 3D model that the engine finds or makes and places
   itself. Such a scene keeps its AI picture, which is the background and the fallback, and has one
   entry per object in `visual-requirements.json`: category `prop`, projection `perspective`,
   `preferred_formats` `["glb"]`, the plain English name first in `concept`. For an object of
   `input.local_visuals`, copy its `category` and `features` exactly, `asset:...` included. People,
   crowds, named places and evidence stay `photo` or `ai_image`; a landform, plant or rock in
   general may be a `model` or `render`. A scene that explains a movement says it in `choreography`; `actions` in the requirement
   ("pestle rises and falls") is only for a scene without one, and otherwise stays empty. A rigid
   turn of the whole object (action says rotate, spin or berputar) works on a still model and may set
   `rpm` from 0.1 to 30. The narration, `picture` and
   `concept` always describe the same real mechanism.
   For a scene that changes to `photo`, or a photo the notes dislike, clear its `assets`, set
   `search_terms`, and run `scripts/scene_photos.py search` and `choose` as in develop. Remove the
   credit line of a photo that is no longer used.
   For a picture the notes dislike, clear that scene's `assets` and say in `visual.picture`
   (English, one or two sentences) what fills the frame and what it must not look like. Then run
   `python3 scripts/scene_images.py videos/<video_id>`, whatever `VE_IMAGE_STRATEGY` says: it makes
   a picture for every scene without `assets`, including scenes of an older Video that were drawn.
   You cannot see the pictures: do not redo one the script made, and say in the QA note that it was
   not checked by eye. When a picture cannot be made, name the scene and the reason in the QA note
   and finish: packaging tries again, so never fail the task or hold for a human because of a picture.
3. Never create or change anything under `videos/<video_id>/package/`. Studio runs the package
   build as its own `package` task after the revision is accepted, and the runner drops
   what a `revise` attempt writes there.
4. Keep `videos/<video_id>/visual-requirements.json` true to the revised script: add what a new
   scene must show, drop what no scene needs any more. Never name an asset
   or its ID, except the `asset:...` feature copied from `input.local_visuals`.
   Every requirement must be made: each of its scenes shows it.
   Write the revision QA note at `videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md`, with
   `<revision>` exactly the `revision` in the `handoff.md` front matter (when the revision stays
   `1.0`, update `-r1.0.md`; when it is bumped to `1.1`, the new file is `-r1.1.md`). The note must
   contain `- **Decision ID:** <id>`, `- **Tanggal:** <YYYY-MM-DD>` and `- **QA:** PASS` as its
   first lines, then the findings; a scene whose picture could not be made is a finding
   there, never `QA: FAIL` and never a missing note. Studio holds the task when the note for the
   handoff revision is missing or does not say PASS.
5. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is replaced by a photo or an AI picture, never by shapes), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
6. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`. For an unsourced
   core claim, add `"cause": "unsourced_claim"`: Studio runs the task once more with that claim to
   remove or soften. When `input.repair` exists, an earlier attempt failed with `input.repair.errors`:
   fix exactly those errors and keep everything else; for `claim.unsourced`, remove the claim or word
   it so that no source is needed, and add no new fact.
