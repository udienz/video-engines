# Studio task: revise

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` and `videos/<video_id>/metadata/review-notes.md` (the owner's notes).
2. Follow the `video-rewrite` skill in its **Studio mode** section: change only what the notes
   ask for, keep scene IDs, and never reuse the ID of a removed scene.
3. Never create or change anything under `videos/<video_id>/package/`. Studio runs the package
   build as its own `package` task after the revision is accepted, and the runner refuses a
   `revise` attempt that writes there (`only a package task writes package files`).
4. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
