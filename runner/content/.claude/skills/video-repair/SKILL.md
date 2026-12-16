---
name: video-repair
description: >
  Internal capability, not for the user to call: fixes shots that failed a gate
  or the media QA by re-rendering only those shots, using key frames and
  checksums to prove the fix. Agents must not call it.
user-invocable: false
---

# Video Repair

Use inherited conventions when `shared_conventions_loaded: true`;
otherwise read only the convention sections relevant to repair.

## Tasks

1. Read the failure report (`qa/report.json`, the reviewer note, or the gate output) and
   decide which scenes are affected, then write them down as the expected set.
2. Fix the root cause in the scenes file, the voice, or the scene code, not the symptom.
   Keep the old plan: `cp <work>/plan/plan.json <work>/plan/plan.before.json`.
3. Run `video-render/scripts/render.py` again, with `--redo-voice` if the narration
   changed (voice and align redo every scene, which takes seconds; an unchanged scene keeps
   its hash only if its voice and word timing come out the same, which `shot_diff.py` in the
   next step will show). It renders only scenes whose hash changed; the others reuse their
   cached shots.
4. Prove the repair touched what it should:
   `python3 "${CLAUDE_SKILL_DIR}/scripts/shot_diff.py" '<plan.before.json>' '<plan.json>' --expect S2,S3`.
   It lists changed, shifted (moved later only because an earlier scene got longer),
   added, removed, and unchanged scenes, and exits 1 if the changed set is not exactly
   the expected one. Tests: `cd scripts && python3 -m unittest test_shot_diff`.
5. Run the failed check again (`qa.py` is part of `render.py`). Count the rounds: three
   failed gate rounds mean stop and write a fallback report; do not do the final render.

## Build status

Built: the scene-level proof (`shot_diff.py`) and the cache that makes a repair render only
changed scenes. Not built: frame-level proof inside a scene (key frames and per-frame
checksums before and after), so a scene that changed in a way you did not intend is caught
only if its hash changed when it should not have.
