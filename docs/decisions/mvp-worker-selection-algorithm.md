# MVP Worker Selection Algorithm

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Ranking eligible workers after capability and resource admission checks

## Decision

Use **hybrid scoring** to rank eligible workers.

The Orchestrator first applies hard eligibility gates. Only workers that satisfy every required capability, health/readiness, lease, hard concurrency, and resource-admission requirement may be scored. Among those eligible workers, rank candidates using a combination of:

- Current resource headroom and active workload.
- Data locality, including availability of required inputs or reusable cache on the worker.
- Suitability and availability of required devices/accelerators.
- Task-specific execution constraints and expected transfer/staging overhead.

Select the highest-ranked eligible worker, subject to the safety and fallback rules below. A score must never make an otherwise ineligible worker eligible.

## Two-stage selection

### Stage 1 — hard eligibility

A worker is excluded if any of the following apply:

- It lacks a required validated capability or compatible capability version.
- It is unhealthy, not ready, offline, or unable to acquire a valid task lease.
- Its hard worker/workload/device concurrency limit is reached.
- Its current resource observations fail the task's admission requirements or are stale where the task depends on those observations.
- It cannot access required input/output storage or satisfy a mandatory execution constraint.
- It cannot safely execute the task's required runtime/device path.

If no worker passes, leave the task pending/retryable with an observable reason. Do not weaken hard requirements to force a placement.

### Stage 2 — hybrid ranking

Rank only the eligible candidates using a documented scoring policy that considers:

1. **Resource headroom:** available CPU, effective container memory, scratch capacity, and applicable accelerator/device capacity after accounting for active work.
2. **Current load:** active task count, workload class, and pressure indicators, interpreted in the context of each worker's actual capacity.
3. **Data locality:** whether required inputs, reusable intermediate artifacts, or useful cache are already accessible locally, reducing staging and transfer cost.
4. **Device suitability:** preference for a worker whose validated accelerator/device path best matches the task, while respecting required versus optional device constraints.
5. **Execution cost/overhead:** estimated staging, transfer, startup, and compatibility overhead when reliable estimates are available.

The score is a ranking aid, not a safety guarantee or promise of exact completion time. Use deterministic tie-breaking so repeated scheduling decisions are explainable.

## Data locality and artifact correctness

- Artifact identity and durable references remain provider-neutral; do not put host-specific absolute paths into task contracts.
- Local cache is an optimization, never the sole source of truth. The NAS remains the durable artifact repository under the accepted storage model.
- A cache hit is valid only when artifact identity/version and integrity metadata match the task input.
- If local data is stale, incomplete, or unverifiable, stage the authoritative artifact from NAS or another approved durable source.
- Do not select a worker solely because it has a local copy if it lacks required capability or safe resource capacity.

## Device and fallback handling

- Required device capabilities are hard gates. Optional device preference may influence ranking only among otherwise eligible workers.
- Do not assume that `/dev/dri` visibility proves workload acceleration. Use validated worker capability and execution-path reporting.
- CPU fallback is permitted only when the task contract explicitly allows it; it is not a ranking shortcut for a task that requires iGPU.
- A worker with a busy exclusive device may remain capability-compatible but is ineligible until the relevant device slot becomes available.

## Scheduling stability and explainability

- Record the selected worker and a compact decision explanation: eligible candidate set, decisive ranking factors, and any rejected-candidate reason codes.
- Avoid rapid oscillation between similarly ranked workers. Use stable tie-breaking and, if needed after observation, a small configurable hysteresis/hold-down policy.
- Re-evaluate placement for each new attempt after failure recovery; do not assume the previous worker is still optimal or available.
- Scoring weights, normalization, tie-break rules, and any hysteresis are configurable implementation details. Do not hard-code unbenchmarked numeric weights into task definitions.

## Relationship to prior decisions

This policy is applied only after:
- [MVP Worker Scheduling](mvp-worker-scheduling.md) capability matching.
- [MVP Resource Management](mvp-resource-management.md) hard concurrency and dynamic resource admission.

It complements, and does not replace, worker health checks, leases, fencing/generation, idempotency, and failure recovery.

## Consequences

### Benefits

- Balances resource pressure and data movement instead of optimizing a single metric.
- Supports heterogeneous CPU/iGPU nodes and future multi-node growth.
- Makes local cache useful without making it authoritative.
- Provides explainable placement decisions and a basis for later benchmarking.

### Trade-offs

- Requires reasonably fresh capacity, load, and artifact-locality information.
- Scoring can be misleading until workload and transfer costs are measured.
- More scheduling telemetry and diagnostics are required than with a simple round-robin policy.

## Deferred

- Exact score formula, factor weights, normalization, and tie-break rules.
- Telemetry sampling/freshness values used by ranking (hard admission safety rules remain governed by Resource Management).
- How local cache presence and artifact locality are indexed/reported.
- Whether network bandwidth/latency and NAS contention are included in scoring.
- Hysteresis, affinity/anti-affinity, and worker stickiness policies.
- Predictive runtime/cost estimation and learning from historical task performance.