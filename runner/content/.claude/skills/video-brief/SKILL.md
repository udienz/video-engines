---
name: video-brief
description: >
  Short research and the script for one video, from what the repository already
  has: sources per claim and the Deliverable file. Use when the user asks for
  video research or a brief ("brief video tentang ...", "/video brief"). Not
  only a storyboard (video-outline) and not a finished video (video-write).
user-invocable: true
argument-hint: "<topic>"
---

# Video Brief

1. Check for a duplicate:
   `python3 "${CLAUDE_SKILL_DIR}/scripts/similar_topics.py" --editorial-root '<this repository>' '<title or angle>'`.
2. Start from existing Topic and research files. Research only what the script
   still needs, at most about five searches, in the main session.
3. Write `deliverable.md` as in steps 1 to 3 of `video-write`. No Concept,
   Treatment, Research Package, or claim ledger is needed.
