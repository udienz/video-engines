# MVP Task Timeout Policy

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Maximum execution duration for production tasks

## Decision

Use **task-class-specific execution timeouts**, configured centrally and tuned using representative workload benchmarks.

A single global timeout is not appropriate for workloads with materially different runtime profiles, such as Remotion rendering, TTS generation, and FFmpeg encoding. Timeout configuration belongs to the Orchestrator/task policy, not to arbitrary worker-local defaults.

## Policy

- Every executable task must resolve to a task class with an explicit configured execution timeout before dispatch.
- The task class provides the default timeout. A validated task-level override may be supported later, but it must be bounded by policy and cannot silently disable the timeout.
- The execution timer begins when the worker has claimed the task and reports that execution has started. Queue waiting and retry backoff do not consume execution timeout.
- Input staging, initialization, and final artifact promotion must be measured separately where practical; their treatment and limits must be made explicit per adapter rather than accidentally hidden by an execution timer.
- Worker heartbeats and lease expiry remain separate liveness mechanisms. A fresh heartbeat does not extend the configured maximum execution duration indefinitely.
- A task that exceeds its execution timeout is marked as timed out by the Orchestrator and cancellation is requested through the normal durable cancellation mechanism.
- Do not mark a timed-out running task as fully stopped until the worker confirms termination or recovery/fencing proves that the old execution can no longer publish results.
- Classify timeout outcomes with a structured reason code and preserve diagnostics, elapsed time, task class, worker identity, and attempt history.
- Timeout does not automatically imply retry. Any retry must satisfy the existing bounded retry policy and the task class must be safe to retry; otherwise transition to HOLD for human review.
- Timed-out or partial attempt outputs must not be promoted as final artifacts.

## Initial task-class coverage

The task taxonomy must define separate timeout policy entries for at least:
- Remotion/rendering
- TTS/audio generation
- FFmpeg/media encoding and transcoding
- Other task classes as they are introduced

The initial values are configuration placeholders to be established through benchmark runs, not hard-coded guesses.

## Ownership and observability

- PostgreSQL stores the effective timeout policy version/reference, execution start time, deadline, timeout event, and resulting task state.
- The Orchestrator owns deadline evaluation and timeout state transitions.
- Workers report execution start, heartbeat, progress, and termination outcome through the Worker Gateway/API.
- Expose task class, configured timeout, elapsed/remaining time, and timeout outcome in operational diagnostics.
- Record whether termination was confirmed, still pending, or completed through fencing/recovery.

## Relationship to existing controls

- Timeout is distinct from queue wait, retry backoff, worker heartbeat/lease expiry, and user-requested cancellation.
- A timeout-triggered stop uses the accepted cancel-only task-control protocol; it does not introduce pause/resume or preemption.
- If a worker disappears, lease expiry and fencing/reconciliation remain authoritative for preventing stale results.
- Worker selection and capability/resource admission are unchanged.

## Consequences

### Benefits

- Different workloads receive realistic limits without imposing a single unsuitable global ceiling.
- Benchmark-tuned settings reduce both runaway execution and premature termination.
- Separating execution timeout from liveness and queue waiting makes incidents easier to diagnose.

### Trade-offs

- Each task class needs an owner and benchmark evidence for its timeout.
- Long-tail workloads may require carefully bounded exceptions.
- A timeout request does not guarantee instantaneous process termination.

## Deferred

- Exact timeout values for each task class.
- Whether timeout values are static defaults, size-aware tiers, or bounded task-level overrides.
- Separate limits for input staging, initialization, artifact promotion, and cleanup.
- Warning thresholds and progress-based notifications.
- Timeout escalation/grace periods and adapter-specific termination behavior.
- Deadline/SLA scheduling and adaptive timeout estimation.
