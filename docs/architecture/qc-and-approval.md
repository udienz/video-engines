# Quality Control, Approval, and Publishing Handoff

- Status: Implemented for issue [#46](https://github.com/udienz/video-engines/issues/46). No publishing adapter exists yet: a handoff is a record.
- Code: [`ve_orchestrator.qc`](../../services/orchestrator/src/ve_orchestrator/qc.py), [`ve_orchestrator.publication`](../../services/orchestrator/src/ve_orchestrator/publication.py), [`ve_worker_media.qc`](../../workers/media/src/ve_worker_media/qc.py), migration `0007`
- Related: [Task Execution](task-execution.md), [Data Model](data-model.md)

```
media.qc task  ->  qc.report artifact  ->  qc_result
                                              |
owner decision (approval, per artifact and destination)
                                              |
                                     publication (handoff)
```

We later decided to allow an automatic private upload without this approval ([Automatic Private Publishing](../decisions/mvp-automatic-private-publishing.md), design in [Automatic Private Handoff](automatic-private-handoff.md)). It is implemented and **off until the owner turns on `auto_private` for a destination**. Everything below still applies to every other upload: a person approves, and only a person can make a video public, unlisted, or scheduled.

## QC results

A task output of artifact type `qc.report` is a [`qc-report` v1](../../packages/contracts/README.md) document: checker, checker version, the artifact it checked (ID and SHA-256), a verdict, and the findings. The verdict is `PASS` only when every finding passed.

When the worker reports the result, the Gateway reads the report from the store (at most 256 KiB) and the engine accepts it only if it satisfies the contract and its subject is an input of that task with the same content. Otherwise the whole result is refused with `result.report_invalid` and nothing changes. An accepted report becomes an immutable `qc_result` row bound to the task, the attempt, the report artifact, and the checked artifact, with a `qc.recorded` audit event.

A failed check is a successful task with a `FAIL` verdict. What happens next depends on the severity of the finding that failed ([decision D30](../decisions/mvp-qc-repair-quarantine.md)):

| Failed severity | What the orchestrator does |
|---|---|
| `info`, `warning` | Nothing. The finding stays recorded and the verdict is `PASS` |
| `failure` | The task that produced the checked artifact runs again, at most `VE_EXEC_QC_REPAIR_LIMIT` times per production (default 1). Everything downstream of it goes back to waiting, so the check runs again on the new artifact |
| `critical` | The artifact is quarantined at once: its state becomes `QUARANTINED` and the task that produced it is held for a person |

When the repair budget is spent the artifact is quarantined and its producer is held with `qc.quarantined`. The artifact row, its bytes and its report are kept as the evidence the person acts on, and publication is refused because only a `PROMOTED` artifact can be approved. A quarantine stops one production; other productions keep running. The owner's recovery is the ordinary retry of the held task, which re-runs the producer and the tasks after it.

A later pass does not undo an earlier failure, because two checks may share a checker and apply different rules. We decided the owner may explicitly approve with a QC override and a required reason. The approval records the override and the exact QC result IDs. A new QC result after that decision makes the override stale and requires the owner to review again. This does not change the immutable QC results.

## The gate

| Step | Allowed when |
|---|---|
| Decide `APPROVED` | The destination is enabled and holds a credential ([destinations](../decisions/mvp-publishing-destinations.md)); for an intake package, the destination serves its `brand_id`: that brand's own destination, or one for every brand (`destination.brand_mismatch`, and `destination.brand_unknown` when the package names none); the actor is a person, the artifact is a promoted output of a workflow that succeeded, nothing was handed off to that destination, and the production itself checked it. Every QC result must be `PASS` unless the owner records an explicit QC override with a reason. |
| Decide `REJECTED` | The same, without the QC conditions |
| Hand off | The latest decision for that artifact and destination is `APPROVED`; QC passes, or the approval contains a current owner override covering the exact QC result IDs |

| Code | Meaning |
|---|---|
| `approval.requires_owner` | The actor is not a person |
| `approval.not_reviewable` | The artifact or its workflow is not ready for review: it is still repairing, quarantined, or the production did not succeed |
| `approval.superseded_revision` | A later accepted revision of the same Video is the active one; approve that revision instead |
| `approval.qc_missing`, `approval.qc_failed` | QC is absent or failed |
| `approval.qc_override_stale` | QC results changed after the owner override; review and approve again |
| `approval.already_handed_off` | The decision is final after a handoff |
| `publication.not_approved` | No governing approval |

A decision is append-only and covers one artifact (with its SHA-256) and one destination. The latest one governs. A handoff happens once per artifact and destination; repeating it returns the first one. An editorial `AUTO_ACCEPT` and a passing QC are never an approval.

The dashboard's QC review shows failed measurements with expected values and provides a correction path. Studio-owned Videos link to the Studio script review. Editorial-owned Videos link to their source and open a prefilled correction request containing the QC findings. A correction creates a new package revision; it never rewrites the existing artifact or report.

## Why non-owner routes cannot bypass the gate

- Only the owner API calls the gate, and it requires the owner session, Origin, and CSRF token. Worker and submitter tokens do not authenticate there.
- The module refuses actors that are not people. The one exception, `auto_hand_off`, takes no actor, writes only `AUTO_APPROVED`, and runs only for a destination with `auto_private` on, a platform with a private upload (YouTube), passing QC, a matching brand, no earlier decision of any kind, and never a Studio Video at all: every Studio publication follows an explicit owner action ([Studio autonomy](studio.md#autonomy-stop_at-and-the-schedule-switch)). It records its evaluated conditions in `approval.policy`.
- The database refuses an `AUTO_APPROVED` row unless its policy says private with no publish time and `decided_by` is the fixed `system:automatic-private` (`ck_approval_auto_policy`); no other decision may carry that identity or a policy. An upload with such an approval is forced to private and unscheduled whatever the plan, the package, or the global setting say, and the owner cannot schedule a retry of it (`publication.auto_unschedulable`).
- The database refuses a `publication` whose governing decision is not an approval (`ve.publication_not_approved`), refuses a decision after a handoff, and refuses any change to `qc_result`, `approval`, and `publication`. The trigger and the application take the same advisory lock, so a rejection and a handoff cannot cross.
- A test fails if another module inserts into `approval` or `publication`, or mentions `AUTO_APPROVED` outside the gate and the publisher.
- There is no publishing task type. A publishing adapter must consume `publication` rows; adding one means designing how it proves that it did.

## Choices not confirmed yet

| Choice | Default |
|---|---|
| Scope of a decision | One artifact and one destination (a configured destination ID, such as `youtube-science`) |
| Which checks run | Set per deliverable in the parameters of the [`media.qc`](../../workers/media/README.md) task. With none, the video must be readable and decode completely. Every check also reports black picture areas of 1.5 seconds or more as a warning, which never holds a Video |
| After a handoff | Final. Withdrawing from a platform arrives with the publishing adapters |
