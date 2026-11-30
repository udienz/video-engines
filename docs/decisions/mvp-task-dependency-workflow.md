# MVP Task Dependency and Workflow

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Dependency modeling and execution order for production workflows

## Decision

Use a **DAG-based workflow** (directed acyclic graph). A workflow is a set of tasks connected by explicit dependency edges. Independent tasks may execute in parallel when worker capability, resource, priority, and concurrency policies permit.

Workflow definitions are **database-first**: PostgreSQL stores the canonical, versioned definition as JSONB, alongside relational projections of nodes and dependency edges for efficient querying and scheduling. The JSONB document is authoritative; projections are derived, transactionally maintained, and rebuildable. A published version is immutable; changes create a new version rather than modifying a version already referenced by workflow instances. Each workflow instance pins the exact definition version it started from.

The workflow graph defines dependency order; it does not itself guarantee parallel capacity or bypass the Orchestrator's scheduling controls.

## Core rules

- Each workflow instance references a specific immutable workflow-definition version and contains task instances plus explicit dependency edges.
- PostgreSQL is the canonical source of truth for workflow definitions, version metadata, publication/activation state, workflow instances, and execution state. Git files are not the runtime source of truth for definitions.
- Store each complete canonical workflow definition as a JSONB document per immutable version. Keep the graph self-contained and schema-versioned.
- Maintain relational projections for queryable/schedulable graph elements, at minimum workflow-version nodes and dependency edges, with stable identifiers and indexed references.
- JSONB remains authoritative if a projection is missing or inconsistent. Projections must never become a second independently editable source of truth.
- Publish a validated definition and its relational projections atomically. A partially published version must never be available to create workflow instances.
- Provide a deterministic rebuild/reconciliation path that regenerates projections from the canonical JSONB version and detects projection drift.
- Workflow instances pin the immutable definition version; their materialized task instances and dependency state remain operational records, not edits to the source definition.
- Create and validate a draft version before publishing it. Only published/active versions may start new workflow instances; existing instances remain pinned to their original version.
- Never edit a published version in place. A change creates a new version with its own validation result and lifecycle metadata.
- Record version identity, creation/publication timestamps, and relevant change/audit metadata. Retain old versions while referenced by active or historical workflow instances and their audit/recovery requirements.
- The graph must be acyclic and validated before execution. Reject cycles, missing task references, invalid edge definitions, and unsupported dependency semantics before dispatch.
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

## Workflow definition versioning

- Store the canonical workflow definition and its version metadata in PostgreSQL; do not make a checked-in YAML/JSON file the runtime authority.
- Definition authoring and publication are controlled through the application/API or trusted administrative tooling; workers cannot author, publish, or mutate workflow definitions.
- Validate graph structure and task/edge contracts before publication, then validate task-specific runtime compatibility again before dispatch where worker capability/version constraints apply.
- Starting a workflow instance records the immutable definition version and materializes its task/dependency instances. Later definition changes affect only newly created instances unless an explicit migration mechanism is introduced in a future decision.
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

- The Orchestrator must validate graphs and evaluate dependency readiness correctly.
- Failure, cancellation, and HOLD states can block downstream work and need clear dashboard visibility.
- Parallel branches can increase resource contention; existing admission and fairness policies remain essential.

## Deferred

- Exact PostgreSQL table/column/index design, JSONB schema evolution and compatibility policy, projection rebuild implementation, and migration tooling.
- Definition authoring UX, draft collaboration, approval/promotion workflow, rollback UX, and retention/archival policy.
- Exact dependency edge types and success predicates beyond the MVP default.
- Conditional routing, runtime graph mutation, loops, dynamic fan-out, and sub-workflows.
- Workflow-level retry, cancellation, and partial-success semantics.
- Maximum graph size, task count, and dependency depth limits.
