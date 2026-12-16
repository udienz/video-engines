# QC repair and quarantine

- Status: Implemented (decisions D15 and D30 of the improvement plan, kept in the private workspace). Design in [QC and Approval](../architecture/qc-and-approval.md).
- Code: [`ve_orchestrator.execution.qc_policy`](../../services/orchestrator/src/ve_orchestrator/execution/qc_policy.py), [`ve_orchestrator.execution.transitions`](../../services/orchestrator/src/ve_orchestrator/execution/transitions.py), migration `0021`
- Related: [QC and Approval](../architecture/qc-and-approval.md), [Task Execution](../architecture/task-execution.md), [Data Model](../architecture/data-model.md)

The owner's decision D15 is that a QC failure gets a bounded automatic repair and then a quarantine. D30 fixes what each severity means. This document records how both are carried out, because a severity alone does not repair anything.

## Rules

| Failed severity | Action |
|---|---|
| `info`, `warning` | Report only; the verdict is `PASS` and nothing moves |
| `failure` | Repair: the producer of the checked artifact runs again, within the budget |
| `critical` | Quarantine at once |

The budget is `VE_EXEC_QC_REPAIR_LIMIT`, default 1 repair per production. It is counted from the `qc.repair_requested` audit events of the workflow instance, so a restart loses nothing and no extra table exists.

## Repair

1. The producer of the checked artifact (the task behind `artifact.produced_by_attempt_id`) takes `repair` from `SUCCEEDED` to `READY`, with a fresh retry budget.
2. Its output links (`task_artifact` rows, role `output`) are removed: the next execution writes them again, and the next task resolves exactly one artifact per slot.
3. Every task downstream of it goes back to `PENDING` and its dependency edges are unsolved, so the check runs again on the new artifact.
4. Nothing else changes. The old artifact keeps its row, its bytes and its QC result; only its link to the producer is replaced.

A production whose successors are executing or held is not repaired; the policy raises `qc.repair_blocked` instead of throwing away work in flight.

## Quarantine

1. The checked artifact moves from `PROMOTED` to `QUARANTINED` (migration `0021`). Publication already requires `PROMOTED`, so nothing can be approved or handed off from it.
2. The producer is held with reason `qc.quarantined`, which is what a person sees in the dashboard and the API.
3. An `artifact.quarantined` audit event records the checker, the failed rules, the producing task and the reason.
4. Other productions are untouched.

Recovery is the ordinary retry of the held task: it re-runs the producer and everything after it, and the quarantined artifact stays as evidence. The owner may also approve with a QC override only when the failure is not critical.

## Evidence

`tests/integration/test_qc_repair.py` covers a passing report, a warning, one repair followed by a pass, an exhausted budget, an immediate critical quarantine, a zero budget, a second production that keeps running next to a quarantine, and owner recovery after a quarantine.
