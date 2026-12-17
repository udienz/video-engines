# Studio task: translate

You are running inside a Video Studio task. Nobody can answer questions.

1. Read `.studio/task.json` for the source Video and the target language.
2. Follow the `video-translate` skill in its **Studio mode** section. The source Video is not changed.
3. Copy `visual-requirements.json` unchanged: a translation changes words, not what the Video
   must show. If a translated scene needs a different subject, write the new entry instead of
   editing the one the source Video still uses.
4. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
