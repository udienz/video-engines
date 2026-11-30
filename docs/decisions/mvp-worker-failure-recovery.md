# MVP Worker Failure and Recovery

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Recovery of tasks interrupted by worker, container, node, or dependency failure

## Decision

Use **automatic retry with checkpoint/resume when the execution engine supports a reliable checkpoint mechanism**.

- The Orchestrator detects interrupted work through worker heartbeats, task lease expiry, worker health changes, and reconciliation.
- A task whose worker disappears or loses its lease becomes eligible for recovery after the authoritative state and fencing checks permit it.
- Retry attempts are bounded by the accepted task-class-aware retry policy. Repeated or permanent failures become terminal/failed and visible for operator review; retries must never continue indefinitely.
- Resume from a checkpoint only when the engine can produce and validate a durable, compatible checkpoint for that task.
- If checkpoint/resume is unsupported or the checkpoint is missing, invalid, incompatible, or unsafe, restart the task from the beginning using its durable inputs.
- Never treat an incomplete output as a completed artifact. Only validated outputs are promoted to durable artifact status.

## Failure detection and ownership

- **Worker:** emits heartbeats and reports execution state, progress, health, and failure details through the Worker Gateway/API.
- **Worker Gateway/API:** validates worker identity, lease ownership, generation/fencing token, and result submissions.
- **Orchestrator:** owns authoritative state transitions, lease expiry handling, retry eligibility, attempt accounting, checkpoint selection, and reconciliation.
- **PostgreSQL:** stores task state, attempts, lease/fencing generation, failure classifications, checkpoint references/metadata, and recovery history.
- **Dramatiq + Redis:** carries transient dispatch signals. Queue contents are not the source of truth for recovery.

## Recovery flow

1. Detect a missing heartbeat, explicit worker failure, container/node loss, dependency outage, or expired task lease.
2. Confirm the task lease is expired or otherwise invalidated in PostgreSQL; increment or rotate the fencing/generation token before reassignment.
3. Reject late progress/results from the old worker generation.
4. Classify the failure as transient, permanent, unsupported capability, invalid input/policy, or unknown.
5. For a retryable failure, verify retry budget and backoff eligibility.
6. If a valid durable checkpoint exists and the execution adapter declares compatible resume support, create a recovery attempt from that checkpoint.
7. Otherwise create a fresh attempt from durable task inputs.
8. Re-enter normal capability-based scheduling and resource admission. Do not assume the original worker or node is available.
9. Record the result and recovery metadata in PostgreSQL. Reconciliation must be able to redispatch eligible work if a broker signal is lost.

## Checkpoint policy

- Checkpoint support is declared per task class and execution adapter; it is not a universal worker guarantee.
- Checkpoints must be durable and addressable through provider-neutral artifact references, with integrity metadata such as checksum, schema/version, task identity, and execution compatibility information.
- A checkpoint is usable only for the same logical task and a compatible execution definition/runtime. Do not resume across incompatible script, input, renderer, codec, or worker environment changes.
- Checkpoint writes must be atomic or use a temporary artifact followed by validated promotion. Partial checkpoint files are not resumable.
- Checkpoint data and intermediate outputs follow the accepted storage model: local SSD may be used as scratch, but anything required for recovery must be persisted to NAS before it is considered durable.
- If an engine cannot safely checkpoint (for example, a render operation that only supports whole-job execution), restart from the beginning. Do not invent pseudo-resume behavior.
- Checkpoint frequency and retention are task-class-specific and deferred until implementation and benchmarking.

## Output and side-effect safety

- Workers write to attempt-scoped temporary output locations; they must not overwrite a previously accepted final artifact during a retry.
- The Artifact Storage Manager validates output completeness and integrity before promotion.
- Promotion and external side effects must be idempotent or guarded by stable idempotency keys.
- Stale attempts cannot publish, approve, or promote final outputs after losing their lease/fencing generation.
- Partial files from failed attempts are marked incomplete and cleaned up only under a safe retention/cleanup policy.

## Retry and escalation

- Use the existing bounded, task-class-aware retry policy from the MVP Job Queue decision.
- Retry transient infrastructure failures such as temporary worker loss or recoverable dependency interruption when the retry budget permits.
- Do not automatically retry permanent validation errors, unsupported capabilities, policy violations, or deterministically invalid inputs without a corrected task definition.
- When retry budget is exhausted, mark the task failed/needs-operator-attention with the full attempt history and a clear failure reason. Automatic retry does not mean infinite retry.
- A manual retry after correction creates a new attempt linked to the same logical task or a new task revision, preserving the audit trail.

## NAS and dependency outages

- If NAS is unavailable, workers must not claim durable output/checkpoint promotion succeeded.
- Work that requires durable checkpointing or input access must pause/fail safely when its required storage is unavailable.
- Local SSD scratch is not a substitute for durable recovery state; node loss may destroy it.
- When NAS or another dependency recovers, reconciliation determines which tasks are safe to resume or restart.

## Consequences

### Benefits

- Transient worker and infrastructure failures recover without requiring manual intervention for every incident.
- Supported engines can avoid repeating completed work through validated checkpoints.
- Fencing and attempt-scoped outputs prevent stale workers from corrupting accepted artifacts.
- Unsupported checkpoint cases remain correct through a clean restart.

### Trade-offs

- Checkpoint support varies by execution engine and may require significant storage and validation work.
- Automatic retries consume compute and storage; retry budgets and failure classification are mandatory.
- Durable checkpoints require NAS availability and careful compatibility/version tracking.

## Deferred

- Exact retry counts, backoff schedule, and per-class retry budgets.
- Exact heartbeat and lease-expiry thresholds.
- Checkpoint schema, manifest format, frequency, retention, and cleanup policy.
- Which MVP execution adapters support checkpoint/resume versus restart-only.
- Operator notification and manual retry UX.
- Automated cleanup thresholds for partial outputs and abandoned checkpoints.
