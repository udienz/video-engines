# MVP Worker Failure and Recovery

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Recovery of tasks interrupted by worker, container, node, or dependency failure

## Decision

Use **hybrid recovery**:

1. Retry transient failures automatically, with a bounded attempt count and backoff.
2. Recover work only after the authoritative task lease has expired or been safely revoked, with fencing/generation checks.
3. Use checkpoints only when the execution engine and task contract support safe, validated checkpoint/resume. Otherwise restart the task from the beginning.
4. Move repeated, exhausted, fatal, or unsafe-to-retry failures to `HOLD` for human inspection and an explicit next action.
5. Preserve task history, failure reasons, attempt metadata, and produced artifacts so recovery is auditable and does not corrupt successful outputs.

## Failure classification

Classify failures before applying retry policy:

- **Transient/retryable:** temporary network or NAS unavailability, worker process/container interruption, temporary service unavailability, rate limits, and other failures explicitly classified as recoverable.
- **Fatal/non-retryable:** invalid task contract, unsupported input/codec, missing required capability, deterministic configuration error, invalid credentials/configuration, or an integrity/validation failure that retrying unchanged inputs cannot resolve.
- **Unknown:** unclassified errors are handled conservatively. They may receive only a bounded retry policy if safe; otherwise move to `HOLD` with diagnostic context.

Do not infer retryability solely from an exception string. Use structured error categories/reason codes and preserve original diagnostic details.

## Responsibilities and authoritative state

- **Worker:** emits heartbeats and reports execution state, progress, health, resource observations, and failure details through the Worker Gateway/API.
- **Worker Gateway/API:** validates worker identity, task lease ownership, generation/fencing token, and result submissions.
- **Orchestrator:** owns authoritative state transitions, lease expiry handling, failure classification, retry eligibility, attempt accounting, checkpoint selection, and reconciliation.
- **PostgreSQL:** stores task state, attempts, lease/fencing generation, failure classifications, checkpoint references/metadata, and recovery history.
- **Dramatiq + Redis:** carries transient dispatch signals only. Queue contents are not the source of truth for recovery.

## Recovery flow

1. Detect a missing heartbeat, explicit worker failure, container/node loss, dependency outage, or expired task lease.
2. Confirm the task lease is expired or safely invalidated in PostgreSQL; advance the fencing/generation token before reassignment.
3. Reject late progress/results from the old worker generation.
4. Classify the failure and determine whether it is transient, fatal, or unknown.
5. For a retryable failure, verify the bounded retry budget and backoff eligibility.
6. If a valid durable checkpoint exists and the execution adapter declares compatible resume support, create a recovery attempt from that checkpoint.
7. Otherwise create a fresh attempt from durable task inputs.
8. Re-enter normal capability-based scheduling and resource admission. Do not assume the original worker or node is available.
9. Record the result and recovery metadata in PostgreSQL. Reconciliation must be able to redispatch eligible work if a broker signal is lost.
10. If the failure is fatal, unknown and unsafe, or the retry budget is exhausted, transition the task to `HOLD`.

## Retry policy

- Retry only failures classified as transient or explicitly safe to retry.
- Use a bounded retry budget per task and, where appropriate, per failure category.
- Apply exponential backoff with jitter and avoid synchronized retry storms after a node or NAS outage.
- Keep retry count, last error category, next eligible time, and attempt history in PostgreSQL.
- A retry creates a new execution attempt under the same logical task identity, with a new lease/generation/fencing value.
- Exhausting the retry budget moves the task to `HOLD`; it must not loop indefinitely.
- Exact retry counts, delays, and category-specific budgets are configurable and deferred until workload and failure testing.

## Checkpoint and restart behavior

- Checkpoint/resume is opt-in per worker operation and must be declared in its task/worker contract.
- Checkpoints must be durable and addressable through provider-neutral artifact references, with integrity metadata such as checksum, schema/version, task identity, and execution compatibility information.
- Resume only from a checkpoint validated as compatible with current task inputs and execution environment.
- If checkpointing is unsupported, missing, corrupt, stale, or incompatible, restart from the beginning.
- Do not claim that Remotion, FFmpeg, TTS, or another engine supports safe resume until that specific operation has been tested.
- Checkpoint writes must be atomic or use a temporary artifact followed by validated promotion. Partial checkpoint files are not resumable.
- Anything required for recovery must be persisted to NAS before it is considered durable; local SSD scratch alone is not recoverable after node loss.

## Output and side-effect safety

- Workers write to attempt-scoped temporary output locations; they must not overwrite a previously accepted final artifact during a retry.
- The Artifact Storage Manager validates output completeness and integrity before promotion.
- Promotion and external side effects must be idempotent or guarded by stable idempotency keys.
- Stale attempts cannot publish, approve, or promote final outputs after losing their lease/fencing generation.
- Partial files from failed attempts are marked incomplete and cleaned up only under a safe retention/cleanup policy.

## HOLD and human recovery

A task enters `HOLD` when:
- A fatal error occurs.
- Its retry budget is exhausted.
- An unknown failure cannot safely be retried.
- Repeated failures indicate a systemic issue (for example, persistent NAS or device failure).
- Integrity checks fail or the task's inputs/configuration require human correction.

The HOLD record should expose:
- Human-readable summary and structured failure category.
- Attempt count and relevant timestamps.
- Worker/node identity and capability/runtime metadata.
- Relevant logs/diagnostic references, without leaking secrets.
- Input, checkpoint, and partial-output artifact references.
- Whether a safe retry, restart-from-checkpoint, restart-from-zero, or cancellation is available.

A human action is required to resume or cancel a held task. Correcting the underlying issue may be required before retrying. Manual retry after correction creates a new attempt linked to the same logical task or a new task revision, preserving the audit trail.

### Amendment 2026-12-17: a capability hold ends when the capability comes back

Some holds do not describe a defect in the work. A worker reports
`render.three_d_worker_required`, `render.three_d_required` or
`render.animation_story_required` when the bundle in front of it needs a renderer it does not
offer; the package is fine and the next worker draws it. Waiting for a person to notice a worker
that has since been upgraded is the manual step D09 and D14 remove.

So the scheduler resumes those three holds by itself, once per task, when a worker that validated
the capability is online with fresh telemetry. The transition records
`state_reason_code = scheduler.capability_available` with the system actor, so it appears in the
audit trail like any other transition, and the retry budget starts fresh. If the task fails for the
same reason again, the hold stays and a person decides: one automatic resume, never a loop.

Nothing else changes: a quarantined artifact, an exhausted retry budget, an owner-input hold and an
unknown failure still need a person.

## NAS and dependency outages

- If NAS is unavailable, workers must not claim durable output/checkpoint promotion succeeded.
- Work that requires durable checkpointing or input access must pause/fail safely when its required storage is unavailable.
- Local SSD scratch is not a substitute for durable recovery state; node loss may destroy it.
- When NAS or another dependency recovers, reconciliation determines which tasks are safe to resume or restart.

## Observability

Record and expose:
- Worker heartbeat and lease expiry/revocation events.
- Task attempt number, retry delay, retry budget, and next eligible time.
- Failure category/reason code and diagnostic references.
- Checkpoint creation/validation/resume outcomes.
- Stale-generation result rejection.
- HOLD transitions and human recovery actions.
- Queue wait, execution duration, recovery duration, and repeated worker/node failures.

## Consequences

### Benefits

- Transient worker and infrastructure failures recover without manual intervention for every incident.
- Supported engines can avoid repeating completed work through validated checkpoints.
- Bounded retries prevent infinite loops and resource exhaustion.
- Fatal/repeated failures become visible and require human judgement.
- Fencing and attempt-scoped outputs protect against stale workers and partial outputs.

### Trade-offs

- Failure classification and retry policy need careful testing.
- Lease and fencing correctness is essential to avoid duplicate side effects.
- Checkpoint support varies by execution engine and may require significant storage and validation work.
- Human HOLD handling adds an operational review step.

## Deferred

- Exact retry budgets, exponential-backoff parameters, and jitter ranges.
- Exact heartbeat cadence, lease duration, and expiry grace period.
- Failure taxonomy and per-category policy table.
- Checkpoint schema, frequency, retention, and cleanup policy.
- Which MVP execution adapters support checkpoint/resume versus restart-only.
- HOLD notification channel and operator UI.
- Automated circuit breakers for repeated node, NAS, or provider failures.
