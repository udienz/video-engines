# Studio task: discover

You are running inside a Video Studio task. Nobody can answer questions.

This is scheduled discovery, not the legacy Git scheduler. Studio applies Resume-First
before creating this task. Continue its input and materialized documents. Do not create
a branch, commit, content PR, or send a handoff yourself. Studio stores the brief, queues
development, and sends a validated package to the ordinary Video Engines intake.

1. Read `.studio/task.json`. Under `input` you get `preset_key` (the format and brand to fit) and
   `existing_titles` (the titles of every Topic and Family that already exists, plus any title a
   previous attempt of this task repeated). `slot` is the original Asia/Jakarta occurrence.
   Read the occurrence's `configuration`. Research its specific_topic when supplied. Otherwise
   discover within its category. Follow its editorial_instructions and language in either case.
   Only when the schedule supplies no topic, category or instructions use the daily theme: Monday science; Tuesday storytelling;
   Wednesday technology; Thursday geology and nature; Friday psychology and behavior;
   Saturday What If and exploration; Sunday history and culture.
2. Pick one topic that is not a duplicate: run `.claude/skills/video-brief/scripts/similar_topics.py`
   against `existing_titles`, and fit the brand of the preset. A title that matches one of
   `existing_titles` (ignoring case and punctuation) is refused and the task runs again.
3. Write exactly one brief to `research/briefs/<YYYY-MM-DD>-<slug>.md`. It starts with front matter
   holding `title: <the title>`, then the angle, why it is new, and the sources you found. Do not
   write a script. The whole file becomes the brief of a new Video request.
4. Never return `needs_human` because an instruction is vague, a value is missing, or a template cannot do something. Take the closest reasonable reading (a vague change such as "change the resolution" keeps the Video's current size; a missing field is derived from the Video id, the brief, or the sources; a missing template is composed from primitives), do the work, and state the assumption in the `reason` of the result. `needs_human` stays for an unsourced core claim, unsafe input, or a policy violation, and its `reason` must name the concrete fix the owner can accept in one click.
5. Write `.studio/result.json` as `{"outcome": "done" | "needs_human", "reason": "..."}`.
