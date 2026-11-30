# MVP Resource Management

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Worker concurrency, resource admission, and runtime telemetry

## Decision

Use a **hybrid resource-management policy**:

1. Every worker has hard concurrency limits. These limits are the safety boundary and cannot be exceeded by normal scheduling.
2. The Orchestrator also uses dynamic resource telemetry (CPU, memory, and applicable accelerator/device capacity) when deciding whether a worker can accept another task.
3. A task is admitted only when both its hard concurrency slot and its declared resource requirements can be satisfied.
4. Resource telemetry may reduce admission below the configured concurrency ceiling; it must never authorize execution beyond the hard limit.
5. If telemetry is missing, stale, or unhealthy, scheduling follows a conservative fail-closed policy for resource-sensitive work rather than assuming capacity is available.

## Responsibilities

- **Worker:** enforces local concurrency limits, reports health and resource observations, and rejects/does not claim work when its local safety limits would be violated.
- **Worker Gateway/API:** receives worker health/capacity reports and exposes current eligibility data to the Orchestrator.
- **Orchestrator:** makes authoritative task admission and assignment decisions using task requirements, validated capabilities, hard limits, and fresh resource observations.
- **PostgreSQL:** remains authoritative for task state, leases, worker registration metadata, and durable scheduling decisions. Telemetry snapshots may be ephemeral, but task/lease transitions are durable.
- **Dramatiq + Redis:** transports dispatch signals only; broker delivery is not a resource reservation.

## Hard concurrency limits

- Configure a maximum number of active tasks per worker and, where needed, per workload class or constrained device.
- Enforce limits at both scheduler admission and worker-local execution to protect against duplicate messages, races, stale telemetry, and restarts.
- A worker must not start a task until it has successfully claimed the assignment and acquired the applicable local execution slot.
- Initial concurrency values are deployment configuration and must be conservative. They are not global constants embedded in task contracts.
- A task occupying an accelerator or other exclusive resource may require a dedicated per-device slot even if CPU/RAM capacity remains available.

## Dynamic resource awareness

Worker reports should include, where available:

- CPU utilization and/or available CPU capacity.
- Memory usage and available memory, including container/cgroup limits rather than host totals alone.
- Active task count and remaining concurrency slots.
- Accelerator/device availability and active use where reliably measurable.
- Worker health, readiness, heartbeat timestamp, and telemetry freshness.
- Optional local scratch capacity when a task has a known temporary-storage requirement.

The scheduler should evaluate resource requirements against the worker's effective limits. Host-wide free RAM is not sufficient when the container has a smaller cgroup memory limit.

## Admission rules

1. Match all required task capabilities first.
2. Confirm worker health, readiness, lease eligibility, and fresh enough telemetry.
3. Confirm a hard concurrency slot is available.
4. Confirm reported CPU, memory, accelerator/device, and scratch capacity meet the task's declared requirements and safety margins.
5. Atomically claim/lease the task through the Worker Gateway/API before execution.
6. Re-check local limits immediately before the worker starts resource-intensive work.

Optional preferences may rank otherwise eligible workers but cannot override hard limits or required resources.

## Telemetry and failure behavior

- Telemetry is an estimate for scheduling, not a substitute for OS/container enforcement.
- Define freshness thresholds and conservative safety margins during implementation; do not invent precise thresholds before observing actual workloads.
- Missing or stale telemetry makes a worker ineligible for tasks whose safety depends on that metric. A safe low-risk task may be admitted only if its requirements can be proven from hard limits and available measurements.
- If a worker reports pressure or crosses configured safety thresholds, stop assigning new tasks to it; do not kill active tasks automatically unless an explicit task-specific safety policy requires it.
- Worker-local hard limits remain effective even if the Orchestrator or telemetry service is unavailable.
- Resource exhaustion, task rejection, CPU fallback, and accelerator unavailability must be observable with reason codes.

## Relationship to capability scheduling

Capability-based scheduling determines whether a worker can perform the requested operation. Resource management determines whether it can safely perform it now. Both checks are required for assignment.

For example, a worker may advertise a validated Intel iGPU capability but be ineligible for another GPU-bound task because its accelerator slot is occupied. A CPU fallback is allowed only if the task contract explicitly permits it.

## Consequences

### Benefits

- Prevents uncontrolled concurrency and resource exhaustion.
- Uses live capacity to avoid assigning work to already pressured nodes.
- Keeps worker-local safety even during control-plane or telemetry failures.
- Supports heterogeneous nodes without hard-coding one machine's CPU/RAM/GPU limits into workflows.

### Trade-offs

- Requires resource telemetry and clear task resource declarations.
- Scheduler estimates can be imperfect; OS/container limits and worker-local enforcement remain necessary.
- Initial thresholds and concurrency values need representative workload benchmarks.

## Deferred

- Exact per-worker and per-workload concurrency values.
- CPU and memory admission thresholds and safety margins.
- Telemetry sampling and freshness intervals.
- GPU/iGPU utilization and device-memory measurement strategy.
- Resource reservation/locking model for exclusive devices.
- Priority, preemption, fairness, and starvation policy.
- Whether resource telemetry is stored historically and for how long.
