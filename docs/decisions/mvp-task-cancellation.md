# MVP Task Cancellation

- Status: Accepted
- Decision date: 2026-11-30
- Scope: User-initiated cancellation of queued and running production tasks

## Decision

Use **cancel-only controls for the MVP**. The project owner can cancel a task that is waiting or running. Pause/resume is not part of the MVP.

Cancellation is a durable Orchestrator-controlled workflow transition, not merely deletion of a Dramatiq message or termination of a local process.

## Behavior

- A task that has not started can transition directly to `CANCELLED`; it must no longer be eligible for dispatch.
- A running task transitions to `CANCEL_REQUESTED`. The Orchestrator persists the request in PostgreSQL and signals the worker through the Worker Gateway/API.
- Workers cooperate by checking cancellation at defined safe points and stopping the task and its managed child processes as safely and promptly as the execution adapter permits.
- The worker reports the final cancellation outcome. Only then does the Orchestrator transition the task to `CANCELLED`.
- If the worker is unreachable, retain the durable `CANCEL_REQUESTED` state and reconcile it when the worker/lease state is recovered. Do not report successful cancellation merely because the request was sent.
- Cancellation requests are idempotent. Repeated requests must not create duplicate attempts or corrupt task state.
- Cancellation is not an automatic retry condition. A cancelled task remains terminal unless the owner explicitly creates or starts a new task according to the future API contract.
- A cancellation race with successful completion must be resolved transactionally by the Orchestrator. Preserve the actual terminal outcome and audit the race; never overwrite a validated completed artifact with a partial cancellation output.

## Artifact safety and worker behavior

- Write execution outputs to attempt-scoped temporary locations.
- Partial outputs from a cancelled attempt are not promoted as accepted/final artifacts.
- Release leases and resource reservations only after the worker has stopped or the old execution generation has been fenced and confirmed unable to publish results.
- Reject late results from a cancelled or stale generation.
- A worker should terminate only processes it owns for that task; do not use broad host-wide process-kill behavior.
- If an execution adapter cannot stop immediately, it must document its cancellation checkpoints and report cancellation progress/status rather than claiming pause support.

## Authority and audit

- PostgreSQL is authoritative for cancellation request, task state, lease/generation, and terminal outcome.
- The Orchestrator authorizes cancellation and owns state transitions.
- Workers receive cancellation signals through the Worker Gateway/API; they do not mutate workflow state directly.
- Record requester, request time, reason when supplied, worker acknowledgement, termination outcome, and final transition.
- Only the project owner is authorized to request cancellation in the single-user MVP.

## Explicitly out of scope

- Pause/resume and checkpoint-based interactive suspension.
- Preempting one running task to make room for a higher-priority task.
- Arbitrary process control from the dashboard.
- Automatic retry or automatic recreation after cancellation.
- Guaranteed instantaneous termination for every renderer/encoder.

## Consequences

### Benefits

- A small, predictable control surface for the MVP.
- Avoids implying that Remotion, FFmpeg, or TTS jobs can always be paused and resumed safely.
- Durable state and generation fencing protect artifacts from late worker results.

### Trade-offs

- A running task may take time to reach a safe cancellation point.
- If a worker is unreachable, cancellation remains pending until recovery/fencing resolves the execution.
- Users cannot suspend work temporarily and continue it later.

## Deferred

- Exact cancellation polling/checkpoint interval and termination grace period.
- Per-adapter cancellation capability matrix and escalation behavior.
- Whether cancellation reasons are mandatory and detailed dashboard presentation.
- Future pause/resume support for adapters with proven durable checkpoint semantics.
