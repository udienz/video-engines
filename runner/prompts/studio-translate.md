# Studio task: translate

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` for the source Video and the target language.
2. Follow the `video-translate` skill in its **Studio mode** section. The source Video is not changed.
3. Copy `visual-requirements.json` unchanged: a translation changes words, not what the Video
   must show. If a translated scene needs a different subject, write the new entry instead of
   editing the one the source Video still uses.
4. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is replaced by a photo or an AI picture, never by shapes), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
5. Before reporting success, run the same one-pass editorial QA as `video-write` step 7 on the
   target only. Compare scene order, claims, narration, translated labels, visuals and credits
   with the source. Fix discrepancies in the target and check the corrections. Do not copy a
   source decision or treat a descriptive translation note as a decision. For the target revision
   in `handoff.md` (default `1.0`), write `videos/<target>/handoffs/reviews/<target>-r<revision>.md`
   with `- **Decision ID:** QA-<target>-r<revision>`, `- **Tanggal:** YYYY-MM-DD` and
   `- **QA:** PASS` on separate lines, followed by the checks and findings. Record PASS only
   when the checks pass. Report unresolved QA failures with `needs_human` and a concrete reason.
6. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.

In `publish`, rewrite `thumbnail_text` in the new language and replace `localizations` with the
title and description in another language than this video's (see `templates/studio-files.md`).
