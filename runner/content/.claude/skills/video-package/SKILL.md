---
name: video-package
description: >
  Internal capability, not for the user to call: builds the intake package from
  the final MP4 (handoff, decision record, master asset) and sends it to Video
  Engines through the production-master route. Never publishes. Agents must not
  call it.
user-invocable: false
---

# Video Package

Use inherited conventions when `shared_conventions_loaded: true`;
otherwise read only the convention sections relevant to package.

## Studio mode

In a Studio task this skill runs inside the `package` kind, and only there. A `develop`, `revise`
or `translate` session must not call it: the runner refuses an attempt of another kind that writes
`videos/<video_id>/package/` (`only a package task writes package files`) and holds the task.

## Run

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/package.py" '<master.mp4>' --handoff '<PH-ID>' \
  --editorial-root '<path to repos/video-editorial>' [--url '<URL>' --token-file '<FILE>' [--ca-file '<FILE>']]
```

1. Refuses (exit 3) without a QA report next to the master (`qa/report.json`), with any
   FAIL in it, or unless the outcome is `AUTO_ACCEPT`.
2. Writes `package.json` and `decision.json` into `package/` next to the master, in the same
   shape as `send_handoff.py`, with one asset: `AST-<DELIVERABLE-ID>-MASTER`, role `master`,
   with its sha256 and size.
3. Check intake status before sending. A missing local receipt alone does not justify another
   submission. With URL and token file, the wrapper refuses an existing revision receipt
   (exit 3). Otherwise it delegates to `scripts/send_handoff.py --master`, which checks the
   publication gates and audio origin and records the response in the handoff ledger.
   The wrapper copies a new response to `package/intake-response.json`. An older output
   file can remain after a network error. Check the exit code and the ledger.
4. Without credentials the script exits 4 after writing the preview. Keep credentials outside Git.

Review the receipt under `videos/<video_id>/handoffs/intake/` or the legacy
`production-handoffs/intake/` path and submit it through a branch and PR.
Check the destination policy before submitting. Automatic private upload can follow QC.

Run `python3 -m unittest test_package` from the skill's scripts directory.
