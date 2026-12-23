---
name: video-rewrite
description: >
  Revises an existing video: script, timing, or specific scenes, then re-renders
  only the shots that changed and publishes a new revision. Use when the user
  asks to change, update, or fix a video or its project ("ganti narasi shot 3",
  "/video rewrite", "/video update"). Not for making a new video (video-write)
  or only scoring (video-analyze).
user-invocable: true
argument-hint: "<project> <what to change>"
---

# Video Rewrite

Read `${CLAUDE_SKILL_DIR}/../video/references/konvensi.md` first; it applies
here. Resolve `${CLAUDE_SKILL_DIR}` as an absolute path and reject any path that
is not absolute.

## Steps

1. Read the project, the Deliverable, and the latest QA note.
2. Decide which shots the change affects. Other shots are not touched.
3. Produce a new revision following `docs/identifier-and-versioning.md` in
   `repos/video-editorial`; the old revision is not overwritten.
4. Redo the voice only for the affected shots (`video-audio`), then
   `video-scene` and `video-qa` for those shots.
5. One light QA of the changed shots and a new QA note (`video-write` step 7),
   then deliver (steps 8 and 9).

## Studio mode

Active when `.studio/task.json` exists. Skip branches, commits, pull requests, and sending: a runner
collects the files. Read the owner's notes in `videos/<video_id>/metadata/review-notes.md`, change
only what they ask for, keep scene IDs, and never reuse the ID of a removed scene. End by writing
`.studio/result.json`. The task prompt is `prompts/studio-revise.md`.
A revise keeps each scene's `visual` unless the notes ask for another kind. When they ask for a
better picture, or a scene that chose `ai_image` or has no `visual` is drawn from code while the
Studio image router is configured (`VE_IMAGE_URL`, `VE_IMAGE_MODEL`, `VE_IMAGE_KEY_FILE`, strategy
not `stock_first`), run `python3 scripts/scene_images.py videos/<video_id>` instead of refusing the
change; clear a scene's `assets` list first when the notes want a different picture there. A scene
the script could not fill (router quota or rate limit) keeps its code drawing and is named in the
QA note; it never blocks the revision.

The new revision QA note is `videos/<video_id>/handoffs/reviews/<video_id>-r<revision>.md`, the
revision matching the `handoff.md` front matter; it starts with `- **Decision ID:** <id>`,
`- **Tanggal:** <YYYY-MM-DD>` and `- **QA:** PASS`, and a scene whose picture could not be replaced
is a finding in it. Missing note or a non-PASS line holds the task.

Step 5 of the steps above says "then deliver"; in a Studio task that part is not yours. Do not run
`video-package` and do not create or change anything under `videos/<video_id>/package/`: Studio sends
the `package` task after the revision is accepted, and the runner holds a `revise` attempt that
writes there with `only a package task writes package files`.
## Build status

Built from other parts: steps 2 to 5 use `video-audio`, `video-scene`
(`make_plan.py`), `video-render` (`render.py` re-renders only scenes whose hash changed), and
`video-repair/scripts/shot_diff.py` to confirm only the intended scenes changed. Not built:
working out the affected scenes automatically (do it by reading the diff of the scenes file)
and a script that creates the new revision files under `docs/identifier-and-versioning.md`.
