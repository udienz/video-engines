---
name: video-qa
description: >
  Internal capability, not for the user to call: automatic media checks on a
  draft or final MP4 (specs, loudness, silence, black, white or frozen frames,
  contact sheet) with one result per check, run by scripts/qa.py. Agents must
  not call it.
user-invocable: false
---

# Video QA

Use inherited conventions when `shared_conventions_loaded: true`;
otherwise read only the convention sections relevant to qa.

## Run

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/qa.py" '<video.mp4>' \
  --handoff '<PH-ID>' --editorial-root '<path to repos/video-editorial>' \
  --contact-sheet '<sheet.png>' --json '<report.json>'
```

Needs `ffmpeg` and `ffprobe`; the script uses only the Python standard library
and takes about one second for a 10-second clip.

- `--handoff` reads the expected size, fps, and duration range through
  video-editorial's own loader (`scripts/build_bundle.py`, used in place).
  Without a handoff, pass `--size 1080x1920 --fps 30 --duration-range 90-120`
  yourself; anything not given is not checked.
- `--no-audio-expected` for a silent video. `--duration-target`, `--lufs-target`,
  `--lufs-tolerance`, `--max-silence`, and `--max-freeze` adjust the limits.
- Exit code: 0 when nothing FAILs (WARN is allowed), 1 when any check FAILs,
  2 when the file cannot be read.
- Tests: `cd scripts && python3 -m unittest test_qa` (12 tests on synthetic
  clips, one for each defect the script claims to find).

## What it checks

| Check | FAIL | WARN |
|-------|------|------|
| Codec, size, fps, constant frame rate | not H.264, size or fps differs from expectation | pixel format is not yuv420p |
| Duration | outside the accepted range | more than 15% from the target |
| Audio stream | missing when expected | codec is not AAC, audio and video differ by more than 0.5 s |
| Loudness (EBU R128) | below -50 LUFS (effectively silent) | outside -14 LUFS plus or minus 2, true peak above -1 dBTP |
| Silence inside the video | none | gap of 1.5 s or more (-45 dB) |
| Black or white frames | a span of 1 s or more, outside the first and last 0.5 s | none |
| Frozen frames | none | still image held 8 s or more (static slides can be intended) |

These thresholds are our own defaults, not measured standards. The silence,
black, white, and frozen limits come from the Shanum QA script. Adjust them with
the options when a project needs different ones.

## Not checked

The report lists these as `NOT_CHECKED`, never as passed: visual pops or jumps
at transitions, frame cropping at cuts and screen edges, A/B pixel proof that an
effect is present, and audio clicks. A result without them is not a clean bill
of health. The contact sheet (4x3 tiles) is there for a quick look at the frames.

## Rules

- A FAIL is never rounded up to a pass. Report the check name, the time span,
  and the file path of the evidence.
- Run on a copy or read-only; the script never modifies the video.
- The first run on the real handoff videos has not happened yet; the script was
  validated only on synthetic clips and two spike renders.
- Ideas still to rebuild from `project/youtube-shorts/scripts/` (`fx_gate.mjs`,
  `fx_diff.py`, `frame_check.mjs`): the `NOT_CHECKED` items above. Write them
  fresh; do not copy.
