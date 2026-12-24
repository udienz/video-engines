---
name: video-repurpose
description: >
  Turns an existing video into another Deliverable of the same Concept: cuts a
  long video into several Shorts, or joins several Shorts into one long video.
  Use when the user asks to "potong jadi Short", "gabungkan jadi video panjang",
  "split this video", or "/video repurpose". Not for making a video from a new
  topic (video-write).
user-invocable: true
argument-hint: "<project> <split|compile>"
---

# Video Repurpose

Read `${CLAUDE_SKILL_DIR}/../video/references/konvensi.md` first; it applies
here. Resolve `${CLAUDE_SKILL_DIR}` as an absolute path and reject any path that
is not absolute.

**Outside a Studio task** (no `.studio/task.json`), do not write files: make one Studio request
per new Video as the router says ("Where a Video lives").

## Steps

1. Read the project's Concept and Treatment. One Concept may produce several
   Deliverables; each result is a new Deliverable, not a revision.
2. `split`: pick chapters or parts that stand alone, rewrite the opening and
   closing, and adapt to vertical and Short length.
3. `compile`: order the Shorts into chapters, add transitions and a summary, and
   use the regular-video size only when asked.
4. Finish each new Deliverable with steps 4 to 9 of `video-write`.

## Build status

Not built. It depends on the render chain (`video-render`), which exists, but
there is no code yet for choosing the parts to split or for joining Shorts, and the transitions
and summary scenes need a scene type that does not exist. The format-choice rule follows
DEC-2026-12-01-008 (more than five episodes favours one long video split into chapters).
