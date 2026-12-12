# Automatic Private Handoff

- Status: **Implemented** (#169) as proposed below, with the opt-in choice as the default we set (`auto_private`, off); the other choices in "Proposed, not confirmed" are still defaults we have not confirmed. The automatic path has not run against a real YouTube channel (`auto_private` is off on both destinations as of 2026-12-08); owner-approved uploads have. Written for issue [#169](https://github.com/udienz/video-engines/issues/169)
- Decision it implements: [Automatic Private Publishing](../decisions/mvp-automatic-private-publishing.md) ([#162](https://github.com/udienz/video-engines/issues/162))
- Code it would change: [`ve_orchestrator.publication`](../../services/orchestrator/src/ve_orchestrator/publication.py), the `approval` and `publication` tables in [`schema.py`](../../packages/persistence/src/ve_persistence/schema.py), migration `0001` trigger `ve.publication_not_approved`
- Related: [Quality Control, Approval, and Publishing Handoff](qc-and-approval.md), [Publishing Adapters](publishing-adapters.md)
- Studio Videos: only a Video with `gate_policy.stop_at = publish` is a candidate; any other Studio Video waits for the owner (`auto.studio_waits_for_owner`) and the owner gets `studio.ready_to_publish`. See [Studio, "Autonomy: stop_at and the schedule switch"](studio.md#autonomy-stop_at-and-the-schedule-switch) and [the decision](../decisions/studio-automatic-private-only.md)

We decided that the engine may upload as private without a per-video owner approval. Today that cannot happen, on purpose: the gate refuses actors that are not people, and the database refuses a `publication` whose governing decision is not an `APPROVED` row. This note proposes what records an automatic handoff so those two guards stay meaningful instead of being switched off.

## What the guards protect

| Guard | Today |
|---|---|
| Module | `decide` and `hand_off` refuse an actor whose type is not `user` (`approval.requires_owner`) |
| Database | A trigger refuses a `publication` unless the latest `approval` for the artifact and destination is `APPROVED`, refuses a decision after a handoff, and refuses any change to `qc_result`, `approval`, `publication` |
| Test | Fails if another module inserts into `approval` or `publication` |
| Who calls | Only the owner API, with the owner session, Origin, and CSRF token |

The path must not weaken any of these for a human decision. A worker token or a submitter token must still be unable to approve anything.

## Proposal

Add a second kind of decision, written by the orchestrator itself, not by a person and not through the owner API.

1. **A new `approval.decision` value, `AUTO_APPROVED`**, next to `APPROVED` and `REJECTED`. `decided_by` holds a fixed identifier (`system:automatic-private`), never an OIDC subject. Today the column's comment says it is the person's subject; the comment changes with the migration.
2. **The conditions are recorded, not implied.** A new column `policy` (JSONB, not null only for `AUTO_APPROVED`) stores the evaluation at that moment: the decision record version, the destination, its `brand_id` and the package's, the QC result IDs, `visibility: "private"`, and `publish_at: null`. Evidence for an audit is then in the row, as it is for a human approval (`qc_result_ids`).
3. **The database enforces the part that does not depend on code.** A check constraint on `approval`: `decision <> 'AUTO_APPROVED' OR (policy ->> 'visibility' = 'private' AND policy -> 'publish_at' = 'null'::jsonb AND decided_by = 'system:automatic-private')`. The publication trigger accepts a governing `AUTO_APPROVED` as it accepts `APPROVED`.
4. **The visibility is forced at upload, not trusted from the row.** A `publication` whose approval is `AUTO_APPROVED` is uploaded as private with no publish time, whatever `publication_plan.overrides` or the editorial metadata say. The adapter reads the approval kind with the handoff and ignores a visibility or time field from either source. This is the "must not accept a field that raises the visibility" consequence of the decision.
5. **A new function, `publication.auto_hand_off`**, is the only caller that writes `AUTO_APPROVED`. It takes no actor argument. It runs when a workflow instance reaches `SUCCEEDED`, checks the conditions below, writes the decision and the handoff in one transaction, and records the audit events `approval.decided` and `publication.handoff` with actor type `system`.
6. **Human paths are unchanged.** `decide` and `hand_off` still refuse a non-person. Setting a video public, unlisted, or scheduled is only possible through them. A human `REJECTED` or `APPROVED` after an automatic handoff is refused by the existing `approval.already_handed_off`, because a handoff is final.

## Conditions (from the decision record, made checkable)

| # | Condition | Code on failure |
|---|---|---|
| 1 | The artifact is a promoted output of a workflow that succeeded | `approval.not_reviewable` |
| 2 | Every QC result of the artifact is `PASS`, and the production itself checked it | `approval.qc_missing`, `approval.qc_failed` |
| 3 | The destination is enabled, holds a credential, and serves the package's brand | `destination.*` (as today) |
| 4 | The destination allows automatic private upload (see "Proposed, not confirmed") | `auto.not_enabled` |
| 5 | The platform has a private upload | `auto.no_private_upload` |
| 6 | Nothing was handed off to that destination before | `approval.already_handed_off` |

When a condition fails, nothing is written and the production waits for the owner as it does today. A failure is an audit event with the code, not an error to the submitter.

## Tests that must exist

Each fails if its condition is removed.

- A passing production with an enabled destination produces one `AUTO_APPROVED` approval and one handoff, with `policy` filled.
- One test per condition 1 to 6: the same production with that condition broken produces no approval and no handoff.
- The database refuses an `AUTO_APPROVED` row whose `policy` says anything but private with no publish time, and refuses one whose `decided_by` is not the fixed identifier.
- The adapter uploads as private with no publish time for an automatic handoff even when `overrides` and the package metadata ask for public or a schedule.
- A worker token, a submitter token, and a non-person actor still cannot call `decide` or `hand_off`.
- The test that guards against other modules inserting into `approval` or `publication` is extended to allow only `auto_hand_off` for `AUTO_APPROVED`.

## Proposed, not confirmed

These are our defaults. We have not confirmed them.

| Choice | Default | Why |
|---|---|---|
| Opt-in | A per-destination setting, `auto_private`, off by default | Deploying the change alters nothing until the owner turns it on for a destination; a leaked submitter token ([Intake Reachable from Outside](../decisions/mvp-public-intake.md)) cannot cause uploads on a destination that did not opt in |
| Trigger | When the workflow instance reaches `SUCCEEDED` | The earliest moment at which condition 1 can hold |
| Upload quota | Out of scope here | The decision accepts the quota risk; a rate limit per destination per day is a separate issue |
| Visibility change later | Only through the existing owner path on the platform itself, not the engine | A handoff is final until the withdrawal arrives with the adapters |

## Alternatives considered

- **A separate table for automatic handoffs.** Leaves `approval` untouched, but then the publication trigger needs a second source of truth, and "who may publish" is split in two places. Rejected.
- **A system user in the owner API.** Makes an automated actor look like a person and removes the guard's meaning. Rejected.
- **Letting `APPROVED` carry the policy.** Cannot tell a person's decision from an automatic one in an audit, and cannot constrain the visibility in the database. Rejected.

## Documents that change at implementation

[`qc-and-approval.md`](qc-and-approval.md) (the gate table, "Why it cannot be bypassed", and the sentence that says the path is not implemented), [`publishing-adapters.md`](publishing-adapters.md) (privacy is forced for an automatic handoff), the decision record (status "Implemented"), and the data model document.
