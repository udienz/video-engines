# MVP Task Dependency and Workflow

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Dependency modeling and execution order for production workflows

## Decision

Use a **DAG-based workflow** (directed acyclic graph). A workflow is a set of tasks connected by explicit dependency edges. Independent tasks may execute in parallel when worker capability, resource, priority, and concurrency policies permit.

Workflow definitions are **database-first**: PostgreSQL stores the canonical, versioned definition as JSONB, alongside relational projections of nodes and dependency edges for efficient querying and scheduling. The JSONB document is authoritative; projections are derived, transactionally maintained, and rebuildable. A published version is immutable; changes create a new version rather than modifying a version already referenced by workflow instances. Each workflow instance pins the exact definition version it started from for its entire lifecycle; MVP does not migrate existing instances to newer or reactivated versions.

The workflow graph defines dependency order; it does not itself guarantee parallel capacity or bypass the Orchestrator's scheduling controls.

## Core rules

- Each workflow instance references a specific immutable workflow-definition version and contains task instances plus explicit dependency edges.
- PostgreSQL is the canonical source of truth for workflow definitions, version metadata, publication/activation state, workflow instances, and execution state. Git files are not the runtime source of truth for definitions.
- Store each complete canonical workflow definition as a JSONB document per immutable version. Keep the graph self-contained and schema-versioned.
- Maintain relational projections for queryable/schedulable graph elements, at minimum workflow-version nodes and dependency edges, with stable identifiers and indexed references.
- JSONB remains authoritative if a projection is missing or inconsistent. Projections must never become a second independently editable source of truth.
- **Automatic publishing and activation:** once all strict publish-time validations pass, atomically publish the canonical definition and its relational projections, then make that version the active/default version for new workflow instances. No separate human approval or activation step is required. If any validation fails, reject the entire version; a partially published or active version must never be exposed.
- Provide a deterministic rebuild/reconciliation path that regenerates projections from the canonical JSONB version and detects projection drift.
- **Immutable instance pinning (MVP):** each workflow instance remains bound to the exact immutable definition version resolved at creation for its entire lifecycle. Publishing, activating, or reactivating another version affects only newly created instances; it never changes an existing instance's definition reference.
- Do not provide manual or automatic workflow-instance migration in the MVP. If an old instance cannot safely continue because its required adapter/runtime or migration support is unavailable, place affected work in a structured blocked/HOLD state for explicit operational handling; never silently switch it to another definition version.
- Materialized task instances and dependency state remain operational records, not edits to the source definition.
- Create a draft version and automatically publish and activate it after all strict publish-time validations pass. Publication and the update of the workflow's active/default-version pointer must be atomic, so new workflow instances resolve to the newly activated version only after the complete transaction commits. No manual approval or activation gate is part of MVP. Any validation error rejects the whole version and leaves the previously active version unchanged. Existing instances remain pinned to their original version.
- Never edit a published version in place. A change creates a new version with its own validation result and lifecycle metadata.
- **Rollback by reactivation:** the project owner may select a previously published immutable version and reactivate it as the active/default version for newly created workflow instances. Reactivation changes only the active-version pointer; it does not copy, rewrite, republish, or mutate the selected version.
- Commit reactivation atomically in PostgreSQL and record the selected version, previous active version, actor, timestamp, and supplied reason in the audit history. Existing workflow instances remain pinned to their original versions; rollback does not migrate, cancel, or alter running instances.
- Reactivation does not bypass per-attempt runtime validation. The selected version must still satisfy current worker/runtime/resource/storage conditions before its tasks are dispatched.
- Record version identity, creation/publication timestamps, and relevant change/audit metadata.
- > **Superseded for MVP:** the retention and cleanup rules in this bullet and the next two are replaced by [MVP Workflow Lifecycle and Operations](mvp-workflow-lifecycle-and-operations.md) section 2: every published version is retained indefinitely and no automatic archival or deletion runs in MVP. They stay here as the conditions any future cleanup decision must meet.
- **Reference-based retention:** retain a published version while it is referenced by any active workflow instance, retained historical workflow instance, rollback/active-version pointer, audit record, or recovery/reproduction requirement. Do not delete or make unavailable any version still needed by those references.
- Once a version has no protected references, it may be archived or deleted after the configured retention period and applicable audit/recovery requirements are satisfied. Preserve enough version metadata and audit history to explain retention and cleanup actions; archival must preserve integrity and allow restoration when required.
- Retention/cleanup must be reference-aware and race-safe: re-check references transactionally before deletion, and never remove a version that became referenced again (for example, through rollback/reactivation or a new workflow instance).
- **Publish-time strict validation:** before publication, validate the complete graph structure and all static contracts. Reject cycles, missing/duplicate task identifiers, dangling or invalid edges, unsupported dependency semantics, malformed task definitions, missing required parameters, and incompatible input/output artifact contracts. Publication is all-or-nothing; any error blocks the entire version.
- **Runtime validation before dispatch:** re-check dynamic execution conditions for each task attempt, including worker capability and supported versions, runtime adapter compatibility, worker health/readiness, resource admission, storage/artifact availability and integrity, and current execution constraints. Runtime validation does not mutate the immutable definition.
- If runtime validation fails, do not dispatch the task. Keep it pending/blocked or route it to the appropriate failure/HOLD state with a structured reason; re-evaluate transient conditions when appropriate.
- A task becomes dependency-ready only after all required predecessor tasks reach their configured successful completion condition.
- Tasks with no unresolved dependencies may become eligible concurrently. The Orchestrator still applies priority/anti-starvation, capability matching, worker health, leases, hard concurrency, and dynamic resource admission.
- A task's successful completion condition is explicit in its contract; merely starting or producing an intermediate artifact does not satisfy a dependency.
- Dependency evaluation and workflow/task state transitions are owned by the Orchestrator and persisted in PostgreSQL. Dramatiq/Redis messages remain dispatch signals only.
- Preserve the graph definition/version and dependency outcomes for audit and reproducible recovery.

## Failure and cancellation behavior

- If a prerequisite fails, dependent tasks remain blocked; do not dispatch them as if the prerequisite had succeeded.
- A failed prerequisite follows the existing retry/HOLD policy. Once it is successfully recovered, the Orchestrator may make its dependents eligible.
- If a prerequisite is cancelled, dependent tasks remain blocked until an explicit workflow-level resolution is defined; do not silently treat cancellation as success or automatically skip descendants.
- A task in HOLD blocks downstream tasks that require its successful output.
- Cancellation of an individual task does not automatically cancel every task in the workflow. Workflow-wide cancellation semantics are deferred.
- Partial or invalid artifacts never satisfy a dependency; only validated, promoted artifact references can be consumed downstream.

## Execution and artifact handoff

- Dependency edges may declare required output artifact contracts/references, not machine-specific filesystem paths.
- Downstream tasks consume durable artifact references through the Artifact Storage Manager; local cache may accelerate access but is not the source of truth.
- Independent branches may run concurrently, while join tasks wait for all required predecessor conditions.
- A workflow may contain sequential chains, parallel branches, and join points within the same DAG.
- Task retries reuse the workflow dependency model and do not create implicit duplicate downstream tasks.

## Workflow instance migration policy

- **Immutable pinning for MVP:** a workflow instance is permanently associated with the exact immutable definition version selected when the instance is created.
- Publishing a new version or reactivating an older version changes the default only for future instances; it does not alter, migrate, or rematerialize existing instances.
- Manual and automatic migration of running workflow instances are out of MVP scope. Do not add an implicit migration path or silently substitute a definition version.
- If an instance cannot safely proceed with its pinned version because a required adapter, runtime, or schema-migration component is unavailable, keep the affected task/workflow blocked or in HOLD with a structured reason and require explicit operational resolution.
- Schema normalization/migration is distinct from workflow-instance migration: supported schema migrations may derive a current normalized representation from the pinned immutable definition without changing the instance's definition-version identity.

## Workflow definition schema evolution

- **Automatic schema migration:** when a stored definition uses an older supported schema version, the Orchestrator's migration layer automatically applies a deterministic, ordered migration chain to produce the current normalized representation before strict validation, projection rebuild, workflow-instance materialization, or execution.
- Never overwrite or mutate the original canonical JSONB document of a published definition. Preserve its original `schema_version`, immutable definition-version identity, and checksum. The migrated/normalized representation is derived data and may be cached or persisted separately with its source version and target schema version.
- Every migration step must be versioned, deterministic, testable, and idempotent. Record the migration-chain/version identity and source/target schema versions so the normalized result can be reproduced and audited.
- If a migration is missing, ambiguous, lossy, or fails validation, stop processing that definition and surface a structured error; do not guess, silently drop fields, or partially migrate it. Do not dispatch tasks from an invalid migrated representation.
- Workflow instances continue to pin the original immutable definition version. Their effective normalized representation must be reproducible from that version and the recorded migration-chain version; migration does not silently create a new published definition version or change the active-version pointer.
- Retain migration code/compatibility metadata for as long as any protected workflow definition or workflow instance may need it for execution, rollback, audit, or recovery. Database backup/restore must include the migration metadata required to reproduce normalized definitions.

## Workflow definition versioning

- Store the canonical workflow definition and its version metadata in PostgreSQL; do not make a checked-in YAML/JSON file the runtime authority.
- Definition authoring and publication are controlled through the application/API or trusted administrative tooling; workers cannot author, publish, or mutate workflow definitions.
- Apply strict publish-time validation to graph structure and static task/input/output contracts; any error rejects publication of the complete version.
- Apply runtime validation again before each dispatch for dynamic capability, worker/runtime version, health, resource, storage, and artifact availability constraints. Runtime validation cannot rewrite the published definition.
- Starting a workflow instance resolves the workflow's active/default version and records that immutable version ID before materializing task/dependency instances. Later publication, activation, or rollback affects only newly created instances; existing instances remain pinned for their entire lifecycle.
- Database backups must include workflow definitions and version metadata alongside operational workflow state.

## MVP scope boundaries

- Support static DAG definitions validated before a workflow instance starts.
- Support parallel execution of independent ready tasks, subject to current scheduling and resource limits.
- Do not require arbitrary runtime graph mutation, cycles, loops, or unbounded dynamic fan-out in the MVP.
- Conditional branches, dynamic task generation, map/reduce-style fan-out, sub-workflows, and workflow-wide cancellation policies are deferred until concrete use cases require them.
- The DAG is an execution model, not a mandate to introduce a separate workflow engine or microservice; the existing Orchestrator remains authoritative.

## Consequences

### Benefits

- Independent work can run concurrently without sacrificing explicit dependency correctness.
- Sequential, parallel, and join patterns fit one consistent model.
- Versioned graph definitions and durable artifact references improve recovery and auditability.

### Trade-offs

- The Orchestrator must implement strict publish-time validation and repeat dynamic runtime eligibility checks before dispatch.
- Failure, cancellation, and HOLD states can block downstream work and need clear dashboard visibility.
- Parallel branches can increase resource contention; existing admission and fairness policies remain essential.

## Deferred

- Exact PostgreSQL table/column/index design, supported migration-chain range, normalized-representation cache format, projection rebuild implementation, and migration tooling details.
- Definition authoring UX, draft collaboration, manual activation/default-version selection, detailed rollback UX, rollback eligibility rules for schema/runtime compatibility, retention-period values, archival storage/format, cleanup scheduling, and deletion authorization.
- Exact dependency edge types and success predicates beyond the MVP default.
- Conditional routing, runtime graph mutation, loops, dynamic fan-out, and sub-workflows.
- Workflow-level retry, cancellation, and partial-success semantics.
- Maximum graph size, task count, and dependency depth limits.
