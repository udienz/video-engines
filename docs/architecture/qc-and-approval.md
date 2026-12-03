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

We later decided to allow an automatic private upload without this approval ([Automatic Private Publishing](../decisions/mvp-automatic-private-publishing.md)). It is not implemented: everything below still applies.

## QC results

A task output of artifact type `qc.report` is a [`qc-report` v1](../../packages/contracts/README.md) document: checker, checker version, the artifact it checked (ID and SHA-256), a verdict, and the findings. The verdict is `PASS` only when every finding passed.

When the worker reports the result, the Gateway reads the report from the store (at most 256 KiB) and the engine accepts it only if it satisfies the contract and its subject is an input of that task with the same content. Otherwise the whole result is refused with `result.report_invalid` and nothing changes. An accepted report becomes an immutable `qc_result` row bound to the task, the attempt, the report artifact, and the checked artifact, with a `qc.recorded` audit event.

A failed check is a successful task with a `FAIL` verdict. It does not hold the workflow; it closes approval. A later pass does not undo it, because two checks may share a checker and apply different rules.

## The gate

| Step | Allowed when |
|---|---|
| Decide `APPROVED` | The destination is enabled and holds a credential ([destinations](../decisions/mvp-publishing-destinations.md)); for an intake package, its `brand_id` is the destination's brand (`destination.brand_mismatch`, and `destination.brand_unknown` when the package names none); the actor is a person, the artifact is a promoted output of a workflow that succeeded, nothing was handed off to that destination, the production itself checked it, and every QC result of the artifact is `PASS` |
| Decide `REJECTED` | The same, without the QC conditions |
| Hand off | The latest decision for that artifact and destination is `APPROVED`, and QC still passes |

| Code | Meaning |
|---|---|
| `approval.requires_owner` | The actor is not a person |
| `approval.not_reviewable` | The artifact or its workflow is not ready for review |
| `approval.qc_missing`, `approval.qc_failed` | QC is absent or failed |
| `approval.already_handed_off` | The decision is final after a handoff |
| `publication.not_approved` | No governing approval |

A decision is append-only and covers one artifact (with its SHA-256) and one destination. The latest one governs. A handoff happens once per artifact and destination; repeating it returns the first one. An editorial `AUTO_ACCEPT` and a passing QC are never an approval.

## Why it cannot be bypassed

- Only the owner API calls the gate, and it requires the owner session, Origin, and CSRF token. Worker and submitter tokens do not authenticate there.
- The module refuses actors that are not people.
- The database refuses a `publication` whose governing decision is not an approval (`ve.publication_not_approved`), refuses a decision after a handoff, and refuses any change to `qc_result`, `approval`, and `publication`. The trigger and the application take the same advisory lock, so a rejection and a handoff cannot cross.
- A test fails if another module inserts into `approval` or `publication`.
- There is no publishing task type. A publishing adapter must consume `publication` rows; adding one means designing how it proves that it did.

## Choices not confirmed yet

| Choice | Default |
|---|---|
| Overriding a failed check | Not possible. Fix the cause and produce again |
| Scope of a decision | One artifact and one destination (a configured destination ID, such as `youtube-science`) |
| Which checks run | Set per deliverable in the parameters of the [`media.qc`](../../workers/media/README.md) task. With none, the video must be readable and decode completely |
| After a handoff | Final. Withdrawing from a platform arrives with the publishing adapters |
