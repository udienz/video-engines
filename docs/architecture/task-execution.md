# Task Execution

- Status: Implemented in Milestone 4 as a service layer in `ve_orchestrator.execution`. Workers are simulated in tests; the real Worker Gateway and dispatch agent arrive in Milestone 5.
- Decisions: [Worker Failure and Recovery](../decisions/mvp-worker-failure-recovery.md), [Task Cancellation](../decisions/mvp-task-cancellation.md), [Task Timeout Policy](../decisions/mvp-task-timeout-policy.md), [Task Progress Reporting](../decisions/mvp-task-progress-reporting.md), [Task Priority and Fairness](../decisions/mvp-task-priority-fairness.md), [Worker Selection Algorithm](../decisions/mvp-worker-selection-algorithm.md), [Job Queue](../decisions/mvp-job-queue.md), [Dispatch Agent](../decisions/mvp-dispatch-agent.md), [HOLD Notifications](../decisions/mvp-hold-notifications.md), [Observability](../decisions/mvp-observability.md), [Execution Defaults](../decisions/mvp-execution-defaults.md)
- Tables: [Data Model](data-model.md)

PostgreSQL decides everything here. Redis carries wake-up signals. A worker has no authority until it claims an attempt, and a claim is checked against the database.

## Calling convention

Like the [workflow engine](workflow-engine.md), every function takes a SQLAlchemy `Connection`, runs inside the caller's transaction, and never commits. Time is a parameter (`now`), so tests control it. Errors are `VideoEnginesError` subclasses with a stable `code`.

| Module | Role |
|---|---|
| `execution/states.py` | The state and event names and the table of allowed transitions |
| `execution/transitions.py` | `transition_task`, the only code that changes a task's state; dependency evaluation; workflow state refresh |
| `execution/attempts.py` | What a worker may do to an attempt, each call fenced by generation; the failure policy |
| `execution/control.py` | What the owner may do: cancel a task, cancel a workflow, retry a held task, restart an individually cancelled task |
| `execution/scheduling.py` | Hard eligibility, priority with aging, worker ranking |
| `execution/dispatch.py` | Placing ready tasks, the outbox, the relay, the Dramatiq publisher |
| `execution/reconcile.py` | Recovery passes and `tick`, one scheduler pass |
| `loop.py` | Runs `tick` on an interval inside the Orchestrator service |
| `notifications.py` | HOLD notifications and their senders |
| `metrics.py` | Prometheus counters and the database-backed gauges |
| `execution/settings.py` | Every tunable value (`VE_EXEC_*`) |

## State machine

```
PENDING --deps satisfied--> READY --dispatch--> DISPATCHED --claim--> CLAIMED --start--> RUNNING --succeed--> SUCCEEDED
                              ^  \                  |                    |                |  \
                              |   hold (no timeout) | dispatch expired   | retry later    |   hold
                              |                     v (back to READY)    v                v      v
                              +--- backoff elapsed -- RETRY_WAIT <-------+----------------+     HOLD --owner retry--> READY
CLAIMED / RUNNING --request cancel--> CANCEL_REQUESTED --confirmed--> CANCELLED   (timeout stop: --> HOLD)
CANCEL_REQUESTED --valid result arrived first--> SUCCEEDED
PENDING / READY / DISPATCHED / RETRY_WAIT / HOLD --cancel--> CANCELLED
CANCELLED --explicit owner restart (eligible tasks only)--> READY
```

`TRANSITIONS` in `states.py` is the single policy; a test checks every state and event pair, that only an explicit owner restart can leave a terminal state, and that no other module writes `task_instance.state`. Every transition writes an audit event with the actor, the old and new state, and a reason code.

**`FAILED` has no transition into it.** The accepted decisions send every unrecoverable outcome (fatal, unknown, exhausted retries, timeout) to HOLD for a person, and none says when a task becomes `FAILED` instead. The state stays in the schema for a later decision.

What a transition also does:

- `SUCCEEDED` marks the edges out of the task as satisfied and moves every successor whose edges are all satisfied from `PENDING` to `READY`, in the same transaction. An edge is only satisfied after the result passed the artifact check below.
- `HOLD` writes a notification row.
- Every transition recomputes the workflow state from its tasks (see [Workflow Engine](workflow-engine.md#workflow-state)). A workflow with a task on HOLD and nothing else able to progress is `FAILED`; a workflow with a cancelled task and no explicit workflow cancellation is `BLOCKED`.

## Attempts, leases, and fencing

Each dispatch creates an attempt with a **generation**, taken from the task's counter and always higher than before. The task's generation also moves forward whenever an attempt is fenced, so the old generation can never match again.

A worker call is accepted only if the attempt is the task's current one, still active, its generation matches the token the worker presents, and the caller is the worker the attempt was assigned to. Otherwise the call fails with `attempt.stale` (409) or `attempt.not_assigned` and changes nothing. Presenting the right attempt ID with the wrong token is refused too.

| Call | Effect | Notes |
|---|---|---|
| `claim` | `DISPATCHED` to `CLAIMED`, starts the lease | Idempotent for the same worker, so a duplicate message is harmless. A claim after the dispatch lease expired fails with `attempt.lease_expired` |
| `start` | `CLAIMED` to `RUNNING`, sets the deadline | The execution clock starts here, not at dispatch and not during backoff |
| `heartbeat` | Renews the lease | After the lease and grace period expire, the gateway returns `attempt.lease_expired` even before reconciliation. A heartbeat never moves the deadline. The reply says whether a stop was requested and the grace period |
| `report_progress` | Stores phase and, only if given, a percentage | Never renews the lease. A percentage outside 0 to 100 is refused; nothing is invented |
| `complete` | `RUNNING` (or `CANCEL_REQUESTED`) to `SUCCEEDED` | Every output the node declares must be a `PROMOTED` artifact of the declared type, else `result.artifact_invalid` and nothing changes. A `qc.report` output must also pass the [QC checks](qc-and-approval.md#qc-results), else `result.report_invalid`. Idempotent |
| `fail` | Applies the failure policy | If a stop was pending, the failure counts as the confirmation |
| `confirm_cancelled` | `CANCEL_REQUESTED` to `CANCELLED` (or `HOLD` after a timeout stop) | Idempotent |

A result that arrives while a cancellation is pending wins: the validated artifacts are kept, the task succeeds, and the reason code is `cancel.lost_race`.

## Failures, retries, and HOLD

`fail` takes a class: `transient`, `fatal`, or `unknown`. The policy is by class, never by message text.

- **Transient** with budget left: `RETRY_WAIT`, then `READY` again once the backoff ends. The wait is the base delay doubled for each earlier execution, with jitter, capped.
- **Transient** with the budget used up: `HOLD`, reason `retry.exhausted`.
- **Fatal**: `HOLD` with the reason the worker gave.
- **Unknown**: `HOLD`. The decision allows a bounded retry for unknown failures only when it is safe, and no worker can mark one safe yet, so we hold.

The budget counts executions that were claimed. A dispatch nobody claimed does not use it. When the owner retries a held task (`retry_held_task`), the budget starts again and a new attempt is made.

For an individually cancelled task, choose **Ulangi** in the task graph and enter a reason. The owner retry endpoint accepts a restart only for `cancel.owner` in a `BLOCKED` or `RUNNING` workflow once all incoming dependencies are satisfied. A workflow cancellation stays final. The task gets a fresh retry budget. Earlier attempts and audit events remain available. The next dispatch assigns a new generation, and downstream tasks still wait for success.

## Recovery

`reconcile` runs corrections from PostgreSQL state. Each correction is its own small transaction that re-checks its condition under the row lock, so a pass is safe to repeat and safe to run after an interruption.

| Condition | Correction |
|---|---|
| `RETRY_WAIT` and the backoff has ended | Back to `READY`, with `ready_at` reset (backoff does not count as waiting) |
| `DISPATCHED` attempt, lease expired, never claimed | Attempt `FENCED`, task back to `READY` with reason `dispatch.unclaimed`. Keeps its place in line; does not use the retry budget |
| `CLAIMED` or `RUNNING` attempt past lease and grace | Attempt `FENCED`, generation advanced, then the transient-failure policy with reason `lease.expired` |
| `CANCEL_REQUESTED` and the lease expired | Fenced; then `CANCELLED`, or `HOLD` after a timeout stop |
| `RUNNING` and the deadline passed | Stop requested with reason `task.timeout`. It ends in `HOLD`, not in a retry |
| A definition version with unfinished tasks has a drifted projection | Rebuilt from the canonical payload under a version lock. If that fails, the definition stays blocked, an error is logged, and `ve_reconcile_actions_total{action="projection_rebuild_failed"}` counts it |
| `HOLD` for 24 hours | One reminder notification |

`tick` is one scheduler pass: reconcile, dispatch, publish the outbox, deliver notifications. After a pass the loop records `service_heartbeat`, which only the owner's status view reads. A stage that raises is logged and counted, and the others still run. The Orchestrator service runs `tick` on an interval (`VE_EXEC_TICK_INTERVAL_SECONDS`) from its lifespan unless `VE_SCHEDULER_ENABLED=false`.

## Dispatch: priority, gates, ranking, outbox

1. **Order.** Ready tasks, whose backoff has ended, are ordered by effective priority: the stored priority plus aging of one point per full minute of eligible waiting, capped at 30. The stored priority is not changed. Ties go to the task that has waited longest, then the lowest ID. With levels 10, 50, and 90, aging can never lift one level past the next.
2. **Hard gates**, per worker, each with its own reason code:

   | Reason code | The worker is skipped when |
   |---|---|
   | `worker.not_live` | Its last heartbeat is older than the lease duration |
   | `capability.missing` | It lacks a validated capability the task requires |
   | `concurrency.full` | Its active attempts reach its hard limit |
   | `telemetry.stale` | The task declares resources or artifacts and the worker's telemetry is missing or older than 90 seconds |
   | `storage.not_ready` | The task has artifact inputs or outputs and the worker does not report storage ready |
   | `resources.insufficient` | Free CPU, memory, scratch, or a required device is not enough |

   A task is also not dispatched while its definition's projection is inconsistent (reason `definition.projection_unavailable`, a check per version per pass).

   `allow_cpu_fallback` is carried in the definition but not used yet: the mapping from an accelerated capability to its CPU fallback needs the capability registry from Milestone 5.
   A task with a declared input that has no source, or more than one, is held with reason `input.unresolved` ([instance inputs](workflow-instance-assets.md#delivery-to-the-worker)).
3. **Ranking**, only among workers that passed. The score is a weighted mean of resource headroom, free concurrency, how many input artifacts the worker already holds, and how many preferred capabilities it has validated. A score never overrides a gate. Ties go to the lowest worker ID. The candidates, each score and its factors, and every rejection with its reason are stored on the attempt (`placement`).
4. **Nothing eligible.** The task stays `READY` with reason `scheduling.no_eligible_worker`. A task whose class has no configured timeout is held with `timeout.unconfigured` instead of being dispatched.
5. **Dispatch writes three things in one transaction:** the task moves to `DISPATCHED` with the new generation and its timeout, the attempt row is inserted with its lease, and a row is added to `dispatch_outbox`. A crash before the commit leaves nothing behind.
6. **Relay.** `relay_outbox` publishes unpublished rows to the Dramatiq queue recorded on the row (`ve.dispatch.<node-name>`, one queue per node) and marks them. Publishing is at least once: a crash between publishing and marking publishes the row again, and `claim` makes the duplicate harmless. When the broker is down, the failure is counted and the row is tried again on the next pass.

The message is the `dispatch-message` contract: task ID, attempt ID, and the ID of the selected worker so the node agent wakes the right one. It carries nothing else and grants no authority.

Telemetry fields the scheduler reads: `cpu_cores_free`, `cpu_cores_total`, `memory_mb_free`, `memory_mb_total`, `scratch_mb_free`, `devices_free`, `storage_ready`, `cached_artifacts`.

## HOLD notifications

A notification row is written in the same transaction as the move to `HOLD` (for a render workflow of a Studio Video it is a `studio.video_failed` row, see [Studio](studio.md#telegram-messages-about-studio-videos)), with a de-duplication key per HOLD episode. `deliver_pending` sends due rows to every configured sender: a generic webhook (`VE_NOTIFY_WEBHOOK_URL`) and Telegram (`VE_NOTIFY_TELEGRAM_BOT_TOKEN` and `VE_NOTIFY_TELEGRAM_CHAT_ID`). The message holds the workflow key, task ID, reason code, and, if `VE_NOTIFY_DASHBOARD_BASE_URL` is set, a link. A failed delivery is retried with doubling backoff (30 seconds, capped at 10 minutes) up to 10 attempts; then the row stays visible as pending with its last error code. With no sender configured nothing is sent and nothing breaks.

If more than one sender is configured and one fails, the row is retried as a whole, so the sender that already succeeded may deliver it again.

## Metrics

Every service serves Prometheus text at `/metrics`; it must not be routed through the public ingress. The Orchestrator adds counters and gauges read from PostgreSQL when scraped:

| Series | Meaning |
|---|---|
| `ve_dispatch_outbox_unpublished`, `ve_dispatch_outbox_oldest_age_seconds` | Dispatch messages waiting for the broker |
| `ve_tasks_ready_undispatched`, `ve_tasks_ready_oldest_age_seconds` | Ready tasks and how long the oldest has waited |
| `ve_tasks{state}` | Tasks by state, which includes HOLD |
| `ve_attempts_active`, `ve_attempts_lease_overdue` | Executions in flight, and those past their lease |
| `ve_worker_slots{worker,kind}` | Total and used concurrency slots per worker |
| `ve_worker_heartbeat_age_seconds{worker}` | Seconds since the worker's last heartbeat; absent before its first |
| `ve_task_queue_wait_seconds{task_class}` | Histogram: time from ready to claimed, observed at each claim |
| `ve_artifact_transfer_seconds{direction}`, `ve_artifact_transfer_bytes_total{direction}`, `ve_artifact_transfer_failures_total{direction,code}` | What the Gateway spent receiving uploads (`upload`; the time of a download is not observed on the server), the bytes moved either way, and the stable code of each transfer that did not complete (`client.disconnected` for a cut connection) |
| `ve_attempt_duration_seconds{task_class,outcome}` | Histogram: time from start to the reported result (`succeeded` or `failed`); attempts that end by lease expiry or cancel are not observed |
| `ve_notifications_pending` | Notifications not yet delivered |
| `ve_task_transitions_total{to_state}`, `ve_task_retries_total`, `ve_lease_expiries_total`, `ve_stale_rejections_total{operation}`, `ve_reconcile_actions_total{action}`, `ve_outbox_publish_failures_total`, `ve_notification_failures_total`, `ve_tick_failures_total` | Counters since the process started |

The histograms use starting buckets, not measured ones, and are observed when the call is processed, so a call that is repeated after a rollback counts once more. Worker-visible detail per task stays in the owner API; these series are for trends and alerts.

Which stack collects them is decided after this milestone ([Observability](../decisions/mvp-observability.md)).

## Configuration

All values are `VE_EXEC_*` settings with the defaults of [MVP Execution Defaults](../decisions/mvp-execution-defaults.md), plus the values below that M4 added and that are not confirmed yet.

| Setting | Default | Meaning |
|---|---|---|
| `VE_EXEC_TICK_INTERVAL_SECONDS` | 5 | Pause between scheduler passes |
| `VE_EXEC_DISPATCH_BATCH` | 50 | Most tasks dispatched per pass |
| `VE_EXEC_DISPATCH_QUEUE` | `ve.dispatch` | Queue name prefix; the full queue is `<prefix>.<node-name>` |
| `VE_NOTIFY_MAX_ATTEMPTS` | 10 | Delivery attempts per notification |
| `VE_NOTIFY_RETRY_BASE_SECONDS`, `VE_NOTIFY_RETRY_CAP_SECONDS` | 30, 600 | Delivery backoff |
| `VE_SCHEDULER_ENABLED` | true | Whether the Orchestrator service runs the scheduler |
| `VE_PUBLISHING_ENABLED` | true | Allow publishing only for 1, true, yes or on (case insensitive). Omission defaults to true. Other values block handoffs, dispatch, retries and remote metadata access with `publication.disabled` |

Dict values (`VE_EXEC_TIMEOUTS_SECONDS`, `VE_EXEC_PRIORITY_LEVELS`) are JSON.
