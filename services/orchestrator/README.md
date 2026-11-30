# Orchestrator

Own job/task lifecycle coordination, state transitions, scheduling requests, recovery/reconciliation, and human approval gates. PostgreSQL remains authoritative for workflow state.

## MVP task dispatch

The Orchestrator owns authoritative job/task state transitions, eligibility, scheduling, lease policy, retries, and reconciliation in PostgreSQL. It dispatches eligible work through Dramatiq using Redis as the broker. Queue messages are transient dispatch signals (prefer task IDs and contract versions), not workflow state. A PostgreSQL-backed recovery/reconciliation path must safely re-enqueue eligible or expired work. See [MVP Job Queue and Task Dispatch](../../docs/decisions/mvp-job-queue.md).

## MVP worker scheduling

The Orchestrator is responsible for matching task requirements to workers that advertise the required validated capabilities. It must also consider worker readiness/health, lease eligibility, and reported capacity. Required capabilities are hard constraints; preferences only rank otherwise eligible workers. When no eligible worker exists, retain a retryable/pending task with a clear scheduling reason instead of dispatching to an incompatible worker.

Workers claim and validate assignments through the Worker Gateway/API. Dramatiq messages are dispatch signals, not authoritative assignments or workflow state. PostgreSQL remains the source of truth for task state, worker registration metadata, leases, and recovery.

Capability-based selection does not require a separate Redis queue for every capability. Queue topology and worker selection/fairness algorithms remain deferred.

## MVP resource admission

The Orchestrator must enforce hard per-worker concurrency limits and consider fresh resource observations before assigning work. Admission requires a compatible capability, healthy worker, available hard concurrency slot, and sufficient reported CPU, effective memory, accelerator/device, and scratch capacity where the task declares those requirements.

Telemetry can reduce admission below configured limits but cannot override them. Workers also enforce local concurrency immediately before execution. If required telemetry is stale or unavailable, resource-sensitive work is not assigned. If no eligible worker exists, keep the task pending/retryable with a clear reason.

See [MVP Resource Management](../../docs/decisions/mvp-resource-management.md).
