# Studio task: translate

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` for the source Video and the target language.
2. Follow the `video-translate` skill in its **Studio mode** section. The source Video is not changed.
3. Copy `visual-requirements.json` unchanged: a translation changes words, not what the Video
   must show. If a translated scene needs a different subject, write the new entry instead of
   editing the one the source Video still uses.
4. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is composed from primitives), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
5. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
