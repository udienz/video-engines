# MVP Worker Scheduling

- Status: Accepted
- Decision date: 2026-11-30
- Scope: MVP worker eligibility and task-to-worker selection
- Clarified by: [MVP Dispatch Agent](mvp-dispatch-agent.md) (2026-12-01): Dramatiq messages reach a node through its dispatch agent; the worker still claims through the Worker Gateway.

## Decision

Use **capability-based scheduling**.

Tasks declare the capabilities and constraints required to execute. Workers register and report the capabilities they actually support. The Orchestrator selects eligible workers based on capability compatibility and current operational state rather than permanently assigning a worker to one task type.

## Core model

- A task declares required capabilities, optional preferences, and resource constraints as versioned structured metadata.
- A worker advertises supported capabilities, capability versions where relevant, resource limits, current availability, health, and runtime attributes through the Worker Gateway/API.
- The Orchestrator is authoritative for task eligibility, worker selection, lease assignment, and recovery.
- A worker must validate and claim the task through the Worker Gateway/API; receiving a Dramatiq message alone does not authorize execution.
- Dramatiq + Redis remains the dispatch mechanism. Messages should remain small and carry a task identifier and contract version, not a copied worker state or media payload.
- PostgreSQL remains authoritative for task state, worker/node registration metadata, leases, attempts, and scheduling/recovery decisions.

## Capability declaration

Examples of capability names (illustrative, not a frozen taxonomy):

- `render.remotion`
- `media.ffmpeg.cpu`
- `media.ffmpeg.vaapi`
- `media.ffmpeg.onevpl`
- `tts.<provider-or-engine>`
- `asset.<operation>`

Capability declarations must be precise enough to distinguish hardware acceleration from CPU fallback and to express version or compatibility constraints where necessary. Do not advertise iGPU acceleration merely because a worker can see `/dev/dri`; the relevant driver, userspace stack, codec/profile, and workload must have passed validation.

## Scheduling and eligibility

The scheduler should consider, at minimum:

1. Required capability match and any declared version/compatibility constraints.
2. Worker health and readiness.
3. Worker online status and ability to acquire a valid lease.
4. Available CPU, memory, device, and concurrency capacity as reported by the worker.
5. Task-specific constraints such as input/output compatibility and required local execution features.
6. Explicit priority and fairness policy, once those policies are configured.

Preferences may influence selection but must not override hard requirements. A worker that lacks a required capability is ineligible.

## Fallback and failure behavior

- CPU fallback is permitted only when the task contract explicitly allows it or the Orchestrator can safely derive that policy from the task specification.
- If hardware acceleration is required, a CPU-only worker must not silently receive the task.
- If no eligible worker is available, keep the task pending/retryable with a visible scheduling reason; do not dispatch it to an incompatible worker.
- Capability loss, health degradation, or node disconnection must prevent new incompatible assignments. Existing leases follow the established expiry, fencing, and recovery rules.
- Worker reports must distinguish advertised capability, validated capability, and actual execution path where relevant.

## Relationship to queues

Capability-based scheduling is the logical selection policy; it does not by itself mandate one Redis queue per capability. Queue topology, routing keys, priority lanes, and broker-level partitioning remain implementation details to be selected separately. Do not encode a permanent one-worker-per-task-type assumption into task definitions.

## Runtime and portability

- Docker is the default worker runtime; iGPU workers use narrowly scoped device passthrough under the accepted hybrid runtime policy.
- Native workers, if approved as documented exceptions, register the same capabilities and use the same gateway and task contracts.
- Capability names and task requirements must be node-neutral. Do not place host-specific device paths, machine names, or absolute filesystem paths in portable task definitions.
- Local SSD scratch and NAS artifact persistence follow the accepted storage model.

## Consequences

### Benefits

- New nodes and workers can join without rewriting workflows.
- CPU and iGPU workers can coexist while task requirements remain explicit.
- The platform can evolve from one node to multiple nodes using the same scheduling contract.
- Worker implementation and runtime remain replaceable behind capability declarations.

### Trade-offs

- Capability metadata and health reporting need a stable, versioned contract.
- Scheduler decisions need explainable reasons for eligibility and rejection.
- Hardware capability claims require validation and periodic health checks.

## Deferred

- Exact capability registry schema and naming governance.
- Exact resource telemetry and reservation model.
- Worker selection strategy (least-loaded, locality-aware, weighted, or other).
- Priority, fairness, starvation prevention, and preemption policy.
- Redis queue names, routing keys, and priority lanes.
- Whether a task may be split across workers or requires one worker for its full execution.
- Exact stale-capability expiry and worker heartbeat intervals.
