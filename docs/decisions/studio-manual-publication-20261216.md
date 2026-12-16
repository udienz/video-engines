# Every Studio Publication Waits for the Owner

- Status: Accepted
- Decision date: 2026-12-16
- Scope: who may publish a Studio Video, including a private upload
- Supersedes: [Studio Automatic Videos Upload as Private Only](studio-automatic-private-only.md)
- Design: [Studio, "Autonomy: stop_at and the schedule switch"](../architecture/studio.md#autonomy-stop_at-and-the-schedule-switch)

## Decision

We decided that no Studio Video is published without an explicit owner action, private
upload included (KEPUTUSAN D13). The engine no longer uploads a Video of its own accord.

- Every new Video records `gate_policy.stop_at = ready` (`workflow.stop_at_for`), whatever its
  mode and whether or not its schedule is a shadow one. A Video made before this rule keeps its
  recorded value; publication reads it only to explain itself.
- The orchestrator's candidate query leaves out every Studio Video, so none of them is a
  candidate for the automatic private upload; `publication.auto_hand_off` refuses one again with
  `auto.studio_waits_for_owner`. Productions that are not Studio Videos keep the destination's
  opt-in as before.
- A Studio Video that reaches the publish approval waits there, the Video page says so, and the
  owner gets one `studio.ready_to_publish` message. Publishing it, private or not, is the owner's
  decision in the Terbit tab.
- The automatic private upload of [Automatic Private Publishing](mvp-automatic-private-publishing.md)
  stays for productions outside Studio.

## Why

On 2026-12-16 the production database held 24 Studio Videos recorded as `stop_at = publish` and
26 approvals written by `system:automatic-private`: the private upload had already gone out
without a per-video decision. KEPUTUSAN D13 says every publication, including an upload nobody
else can see, follows an explicit owner action. The earlier record chose the private upload as
the stopping point for scheduled and token Videos; we reversed that, and the cost is one click
per Video in the Terbit tab.
