# Orchestrator

Own job/task lifecycle coordination, state transitions, scheduling requests, recovery/reconciliation, and human approval gates. PostgreSQL remains authoritative for workflow state.

## Artifact Storage Manager

`ve_orchestrator.artifacts` owns artifact records, verified promotion, asset registration, and recovery. The Worker Gateway and the API call it as a library, so there is one implementation of the promotion rules ([Artifact Storage](../../docs/architecture/artifact-storage.md)).

## MVP task dispatch

The Orchestrator owns authoritative job/task state transitions, eligibility, scheduling, lease policy, retries, and reconciliation in PostgreSQL. It dispatches eligible work through Dramatiq using Redis as the broker. Queue messages are transient dispatch signals (prefer task IDs and contract versions), not workflow state. A PostgreSQL-backed recovery/reconciliation path must safely re-enqueue eligible or expired work. See [MVP Job Queue and Task Dispatch](../../docs/decisions/mvp-job-queue.md).

## MVP worker scheduling

The Orchestrator is responsible for matching task requirements to workers that advertise the required validated capabilities. It must also consider worker readiness/health, lease eligibility, and reported capacity. Required capabilities are hard constraints; preferences only rank otherwise eligible workers. When no eligible worker exists, retain a retryable/pending task with a clear scheduling reason instead of dispatching to an incompatible worker.

Workers claim and validate assignments through the Worker Gateway/API. Dramatiq messages are dispatch signals, not authoritative assignments or workflow state. PostgreSQL remains the source of truth for task state, worker registration metadata, leases, and recovery.

Capability-based selection does not require a separate Redis queue for every capability. Queue topology and worker selection/fairness algorithms remain deferred.

## MVP resource admission

The Orchestrator must enforce hard per-worker concurrency limits and consider fresh resource observations before assigning work. Admission requires a compatible capability, healthy worker, available hard concurrency slot, and sufficient reported CPU, effective memory, accelerator/device, and scratch capacity where the task declares those requirements.

Telemetry can reduce admission below configured limits but cannot override them. Workers also enforce local concurrency immediately before execution. If required telemetry is stale or unavailable, resource-sensitive work is not assigned. If no eligible worker exists, keep the task pending/retryable with a clear reason.

## MVP failure recovery

The Orchestrator owns failure classification, lease expiry, fencing/generation changes, retry budgets, checkpoint selection, and recovery state transitions in PostgreSQL. When a worker disappears or a lease expires, invalidate the old generation before reassigning work and reject late results from the stale worker.

Retry eligible transient failures automatically within the bounded task-class policy. Resume only from a durable, validated checkpoint supported by the execution adapter; otherwise restart from durable inputs. Re-enter normal capability scheduling and resource admission for every recovery attempt. Permanent validation, policy, or unsupported-capability failures are not blindly retried.

Fatal failures, unsafe unknown failures, repeated systemic failures, and exhausted retry budgets transition the task to `HOLD`. HOLD requires human review and an explicit resume/retry-after-correction or cancel action.

Redis/Dramatiq messages remain transient dispatch signals; PostgreSQL-backed reconciliation must be able to redispatch eligible recovery attempts after broker or node interruption.

See [MVP Worker Failure and Recovery](../../docs/decisions/mvp-worker-failure-recovery.md).

## MVP worker selection

After hard eligibility and resource-admission checks, the Orchestrator ranks eligible workers using hybrid scoring: resource headroom, current load, data locality, device suitability, and expected staging/transfer overhead where reliable. Scoring must never override required capabilities, hard concurrency limits, health/lease requirements, or task resource constraints.

Local cache is only an optimization; validate artifact identity/version/integrity and fall back to staging the authoritative artifact from NAS. Record the selected worker and a concise placement explanation. Re-evaluate placement on every recovery attempt.

Exact score weights, normalization, and tie-break policy remain deferred until representative workloads are benchmarked.

See [MVP Worker Selection Algorithm](../../docs/decisions/mvp-worker-selection-algorithm.md).

## MVP task priority and fairness

The Orchestrator orders ready, eligible waiting tasks by effective priority. Apply bounded priority aging (or an equivalent deterministic anti-starvation mechanism) so lower-priority eligible tasks are not postponed indefinitely. Preserve stable ordering among equivalent effective priorities.

Priority affects waiting-task order only; it never overrides workflow/dependency readiness, required capabilities, worker health, lease rules, hard concurrency limits, or dynamic resource admission. Tasks blocked by unavailable compatible capacity remain pending with an observable reason. Retry attempts re-enter normal ordering after backoff and eligibility checks.

MVP priority is non-preemptive: a higher-priority task does not interrupt a running render/TTS task. Record original/effective priority and dispatch rationale. Exact levels, aging formula, tie-breakers, and Dramatiq queue topology remain deferred.

See [MVP Task Priority and Fairness](../../docs/decisions/mvp-task-priority-fairness.md).

## MVP task cancellation

The project owner can cancel queued or running tasks. A task not yet started becomes `CANCELLED` and must no longer be dispatched. A running task first becomes `CANCEL_REQUESTED`; persist the request in PostgreSQL and signal the worker through the Worker Gateway/API. Transition to `CANCELLED` only after worker confirmation or after recovery/fencing establishes that the old execution cannot continue or publish results.

Cancellation is idempotent and is not an automatic retry condition. Resolve completion/cancellation races without overwriting a validated completed artifact. Keep cancellation requests durable across worker/network interruption; do not claim success merely because a signal was sent. Pause/resume and preemption are out of scope for MVP.

See [MVP Task Cancellation](../../docs/decisions/mvp-task-cancellation.md).

## MVP task timeout policy

Every executable task must resolve to a centrally configured timeout for its task class before dispatch. The execution timer starts when the worker claims the task and reports execution start; queue wait and retry backoff are excluded. Keep input staging, initialization, artifact promotion, and cleanup measurable as separate phases where practical.

The Orchestrator owns deadline evaluation and timeout transitions in PostgreSQL. A timeout triggers the durable cancel-only protocol; do not mark a running task fully stopped until worker termination is confirmed or recovery/fencing proves the old generation cannot publish. Heartbeat/lease expiry remains a separate liveness mechanism and does not extend the maximum execution duration.

Timeout is not automatically retryable. Apply the existing bounded retry policy only when the failure is classified as safe to retry; otherwise transition to HOLD. Preserve timeout reason, task class, configured limit, elapsed time, worker, and attempt diagnostics. Exact class values are deferred until representative benchmarks.

See [MVP Task Timeout Policy](../../docs/decisions/mvp-task-timeout-policy.md).

## MVP task progress reporting

Workers report lifecycle phase, structured status, optional trustworthy percentage, and heartbeat through the Worker Gateway/API. Phase/status is the baseline for every task class; percentage is included only when the execution adapter provides a meaningful progress signal. Do not fabricate an overall percentage by averaging phases without validated weights.

The Orchestrator remains authoritative for lifecycle state, timeout, cancellation, lease, and recovery. Progress and heartbeat are separate: a task may be alive without measurable progress, and progress updates do not replace heartbeat/lease renewal. Accept updates only for the active task attempt/generation; reject stale or cancelled-generation updates.

Persist the latest progress snapshot and relevant timestamps in PostgreSQL. Progress history may be rate-limited or summarized. Distinguish queue wait, staging, active execution, finalization, retry backoff, cancellation, and terminal outcomes where applicable.

See [MVP Task Progress Reporting](../../docs/decisions/mvp-task-progress-reporting.md).

## MVP task dependency and workflow

Store each canonical workflow definition as a schema-versioned JSONB document in PostgreSQL, with relational projections for graph nodes and dependency edges used by queries and scheduling. Before validation, projection rebuild, instance materialization, or execution, automatically migrate older supported schema versions through a deterministic, versioned migration chain. Preserve the original immutable JSONB payload and schema version; keep normalized representations separate and traceable to the source definition and migration-chain version. Stop with a structured error if a required migration is unavailable or fails—never dispatch from a partially migrated definition. JSONB is authoritative; projections are derived, transactionally maintained, and rebuildable, never independently edited. Automatically publish and activate a draft as the workflow's default version for new instances as soon as all strict publish-time validations pass. Atomically commit the canonical version, relational projections, publication metadata, and active/default-version pointer. No separate human approval or activation is required. If any validation fails, reject the entire version and leave the previously active version unchanged. Existing workflow instances remain pinned to their recorded version. Never edit a published version in place: create a new version instead. The project owner can roll back by reactivating a previously published immutable version; this atomically changes the active/default-version pointer without rewriting or republishing that version. Record the actor, timestamp, prior and selected versions, and rollback reason. Existing workflow instances remain pinned to their recorded versions; rollback does not migrate or cancel them. Runtime validation still applies to every task dispatch after rollback. Each workflow instance pins the exact definition version from which its task instances and dependency edges were materialized. Retain a definition version while it is referenced by active or retained historical workflow instances, the active/rollback pointer, audit records, or recovery/reproduction requirements. Only versions with no protected references may be archived or deleted after the configured retention period and applicable audit requirements are met. Re-check references transactionally before deletion to avoid races with new instances or rollback/reactivation. PostgreSQL is authoritative for definition versions, publication state, workflow instances, and execution state; Git files are not the runtime source of truth.

The Orchestrator must be able to detect projection drift and rebuild relational projections deterministically from the canonical JSONB definition. A missing or inconsistent projection must not cause the system to silently execute a graph different from the canonical version.

Represent each workflow instance as a versioned directed acyclic graph (DAG) of task instances and explicit dependency edges. Before publication, strictly validate the entire graph and static contracts: acyclicity, unique identifiers, complete references, valid edges, supported dependency semantics, required parameters, and input/output artifact contracts. When every check passes, automatically publish and activate the version atomically as the default for new instances; if any check fails, reject the entire version, leave the prior active version unchanged, and expose structured validation errors. No manual approval step is required.

Before each dispatch, perform runtime validation of dynamic conditions: worker capabilities and supported versions, adapter/runtime compatibility, worker health/readiness, resource admission, storage/artifact availability and integrity, and current execution constraints. A runtime failure prevents dispatch and is recorded with a structured reason; transient conditions may be re-evaluated. Runtime validation never mutates the immutable workflow definition. The Orchestrator owns both validation stages, dependency evaluation, and workflow/task state in PostgreSQL.

A task becomes dependency-ready only when every required predecessor satisfies its explicit successful completion condition. Independent ready tasks may execute concurrently, but must still pass priority/anti-starvation, capability, health/lease, hard concurrency, and dynamic resource-admission checks. Join tasks wait for all required predecessor conditions.

Failed or HOLD prerequisites block dependent tasks until successfully recovered. Cancellation is not success and must not silently release downstream tasks. Only validated, promoted artifact references satisfy downstream input dependencies. Dramatiq/Redis remains dispatch infrastructure, not workflow state.

MVP supports static validated DAGs; conditional branches, loops, dynamic graph mutation/fan-out, sub-workflows, and workflow-wide cancellation semantics are deferred.

See [MVP Task Dependency and Workflow](../../docs/decisions/mvp-task-dependency-workflow.md).

## Task execution

The task state machine, attempts with leases and fencing, scheduling, the dispatch outbox, recovery, notifications, and metrics live in `ve_orchestrator.execution`, `ve_orchestrator.notifications`, and `ve_orchestrator.metrics`. See [Task Execution](../../docs/architecture/task-execution.md).

## Workflow engine

Drafts, strict validation, publish, rollback, projections, and instance creation live in `ve_orchestrator.definitions` and `ve_orchestrator.instances`. See [Workflow Engine](../../docs/architecture/workflow-engine.md).

## Workflow definition upgrade chain

`ve_orchestrator.definitions.upgrade` turns a stored definition in schema version N-1 or N-2 into the current schema before validation, projection, or execution, without touching the original payload. Each step is a pure function registered once per source version; the result carries the step IDs and a fingerprint that keys the normalization cache in [the data model](../../docs/architecture/data-model.md). Unsupported versions, gaps in the chain, and results that fail the current contract are structured errors (`definition.schema_unsupported`, `definition.upgrade_step_missing`, `definition.upgrade_invalid`). Only schema version 1 exists today, so the production registry has no steps yet.

## MVP workflow lifecycle and operational rules

Workflow instances remain pinned to their creation-time immutable definition version. Rollback and automatic activation affect new instances only; existing instances are never manually or automatically migrated in MVP. Reactivate a historical version only after checksum, supported schema/migration chain, strict definition validation, adapter/task/artifact contract, and audit metadata checks pass. Worker capacity and health remain runtime dispatch checks.

Retain published definition versions indefinitely in PostgreSQL for MVP. Support the current schema and previous two schema versions (N-2); unsupported or un-migratable definitions enter structured HOLD. Store normalized representations as immutable, checksummed PostgreSQL cache records keyed by source version, target schema, and migration-chain fingerprint. Relational graph projections are derived and rebuildable; projection drift blocks scheduling until a transactionally rebuilt projection passes validation.

Definition authoring is single-owner/single-editor with one draft per workflow and optimistic concurrency. MVP dependency edges are required all-of (AND): every predecessor must succeed and promote validated durable artifacts. Retry is task-scoped; explicit workflow cancellation fans out durable cancellation to nonterminal tasks. Workflow success requires every required task to succeed; partial branch outputs remain available but do not count as success.

Strict validation enforces initial limits of 100 task nodes, 500 edges, and dependency depth 20. Conditional routing, loops, dynamic fan-out/graph mutation, map/reduce, and sub-workflows remain deferred. The complete policy, logical PostgreSQL schema contract, migration packaging/testing, and retention/audit safeguards are recorded in [MVP Workflow Lifecycle and Operations](../../docs/decisions/mvp-workflow-lifecycle-and-operations.md).
