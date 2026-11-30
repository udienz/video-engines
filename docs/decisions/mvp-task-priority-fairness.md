# MVP Task Priority and Fairness

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Ordering eligible tasks awaiting worker assignment

## Decision

Use **priority-based scheduling with anti-starvation**.

Tasks carry an explicit priority. The Orchestrator prefers higher-priority eligible tasks, while an aging/anti-starvation policy ensures that lower-priority tasks continue to make progress rather than waiting indefinitely.

Priority affects ordering only. It does not bypass capability matching, worker health, leases, hard concurrency limits, dynamic resource admission, or the worker-selection algorithm.

## Scheduling rules

- Priority is stored as durable task metadata in PostgreSQL and is evaluated by the Orchestrator.
- The Orchestrator selects among tasks that are ready, dependency-satisfied, not on backoff, and otherwise eligible for dispatch.
- Higher-priority tasks are considered first, but eligibility and worker fit remain mandatory.
- Apply priority aging or an equivalent anti-starvation mechanism so a task's effective scheduling priority can increase as its eligible waiting time grows.
- Aging must be bounded and deterministic. It changes scheduling order, not the task's original priority/audit record.
- Preserve FIFO or stable creation-time ordering among tasks with equivalent effective priority, unless a documented tie-breaker is required.
- A task waiting because no compatible worker/resource is available is not made runnable merely by aging; it remains pending with an observable scheduling reason.
- Recovery attempts re-enter normal priority ordering after their retry backoff and eligibility conditions are satisfied.

## Priority ownership and audit

- The MVP project owner or trusted application workflow sets task priority; workers cannot raise their own priority.
- Record original priority, effective priority at dispatch, enqueue/eligible timestamps, and the reason for any priority change.
- Do not allow arbitrary task input or user-supplied metadata to silently escalate priority.
- Priority values/labels and authorization rules must be defined in the task contract/API before implementation.

## Non-preemption

- Priority controls admission/order of waiting tasks; it does not preempt an already-running render or TTS task in the MVP.
- A running task may be interrupted only by the established cancellation, failure-recovery, or explicit operational safety mechanisms.
- Preemption/checkpoint handoff may be considered later only for execution adapters with validated safe interruption/resume support.

## Relationship to worker scheduling

Scheduling is applied in this order:

1. Determine tasks that are ready and eligible by workflow state, dependencies, and retry/backoff rules.
2. Order eligible waiting tasks by effective priority with anti-starvation.
3. For each task, filter workers by required capabilities, health, lease, hard concurrency, and resource admission.
4. Rank eligible workers using the accepted hybrid worker-selection scoring policy.
5. Dispatch through Dramatiq + Redis; PostgreSQL remains authoritative for task state and recovery.

Priority must never cause a task to run on an incompatible or overloaded worker. If no suitable worker exists, retain the task as pending with an explainable reason and continue considering other schedulable work.

## Consequences

### Benefits

- Time-sensitive or explicitly important work can be scheduled ahead of routine batches.
- Aging reduces the risk that low-priority work is indefinitely postponed.
- Durable priority metadata and dispatch explanations make scheduling auditable.
- Non-preemptive MVP behavior avoids unsafe interruption of long-running render workloads.

### Trade-offs

- Aging policy and task priority governance need clear definitions.
- A priority ordering cannot guarantee prompt execution when compatible capacity is unavailable.
- The Orchestrator must distinguish waiting time eligible for aging from time spent blocked by dependencies or retry backoff.

## Deferred

- Exact priority levels, numeric range, and default priority.
- Aging formula, interval, cap, and treatment of dependency-blocked/backoff time.
- Tie-breaking policy for equal effective priority.
- Whether priorities are set manually, inherited from deliverables, or assigned by workflow rules.
- Dramatiq queue topology and broker-level priority support; the logical policy remains Orchestrator-owned.
- Priority quotas, tenant fairness, preemption, and deadline-aware scheduling.