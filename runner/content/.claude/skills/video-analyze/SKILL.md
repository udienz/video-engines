---
name: video-analyze
description: >
  Checks a finished video or a video project and reports prioritized fixes,
  using the same media checks as the gates. Read-only. Use when the user asks to
  check, inspect, or judge the quality of a video ("/video analyze", "cek video
  ini", "periksa video handoff"). Not for fixing (video-rewrite, video-repair).
user-invocable: true
argument-hint: "<project, mp4 file, or handoff audit> [--handoff PH-ID]"
---

# Video Analyze

Read `${CLAUDE_SKILL_DIR}/../video/references/konvensi.md` first; it applies
here. Resolve `${CLAUDE_SKILL_DIR}` as an absolute path and reject any path that
is not absolute.

## Steps

1. Read the project or MP4. No file is changed.
2. Find the expectations. If the video belongs to a handoff, use
   `--handoff <PH-ID> --editorial-root <repos/video-editorial>` so size, fps, and
   duration come from the handoff and its scenes file. Otherwise state the
   defaults you used (Short: 1080x1920, 30 fps).
3. Run `${CLAUDE_SKILL_DIR}/../video-qa/scripts/qa.py` on the video (see
   `video-qa` for options), with a contact sheet and a JSON report written
   under the gitignored `work/` folder (`VE_EDITORIAL_WORK`).
4. Look at the contact sheet. The script cannot judge cropping, pops, or
   whether the picture matches the narration; say what you saw, and say that it
   is a quick look at 12 frames, not a full review.
5. Read the latest review note if the project has one.
6. Report findings by level (critical, high, medium, low) with a suggested fix
   for each, then the list of checks that were not made.

Level mapping: a FAIL from `qa.py` is critical or high; a WARN is medium or
low depending on how far outside the limit it is; `NOT_CHECKED` items go in
their own list.

## Auditing existing handoffs (no MP4 needed)

For handoff packages already in `repos/video-editorial` (for example ones made
before this skill existed), run the audit with Python:

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/audit_handoff.py" \
  --editorial-root '<path to repos/video-editorial>' [PH-ID ...] --json '<report.json>'
```

With no IDs it audits every Video (`videos/*/handoff.md`). Per handoff it:

- runs `evaluate_gates.py` and shows the outcome and any gate that is not PASS;
- builds the intake bundle in a temp folder, which checks the QA note
  (PASS), that each narration equals its quote in the
  Deliverable Brief, and that each asset matches its manifest checksum;
- compares size and fps in the scenes file with the handoff (FAIL if they
  differ) and reports 25 fps files as INFO, since new videos use 30 and old
  files are not changed;
- estimates the narration length from the word count at the F5 rate (about 3 words per second). It
  never speaks the narration: production audio is made once by the Video Engines TTS task, and an
  audit must not make a second voice. An estimate outside `duration_range_seconds` or more than 15%
  from `duration_target_seconds` is a WARN, never a FAIL; the real length comes from that audio;
- runs `check_slop.py` on the narration (set `VE_SLOP_CHECK` to its path; otherwise NOT_CHECKED) and compares titles across handoffs for
  overlap (WARN, a hint to read both, not proof of a duplicate).

It never changes the editorial repo. Always list the checks it cannot make:
claims against sources (the factcheck stage is not built), voice quality, and what the assets look like. An all-PASS audit means the
package is internally consistent, not that its claims are true.
Tests: `cd scripts && python3 -m unittest test_audit_handoff`.

## Not built yet

The 100-point rubric is not built; it will be designed when the skill is
completed and recorded here. Until then report the `video-qa` result as it is
and do not give a numeric score.

When the user asks to check the videos behind handoffs, first confirm that the
MP4 files are reachable. They are not stored in `repos/video-editorial`; they
live in Video Engines or Artifact Storage, or on the user's machine.
