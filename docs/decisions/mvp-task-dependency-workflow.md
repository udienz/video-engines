# MVP Task Dependency and Workflow

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Dependency modeling and execution order for production workflows

## Decision

Use a **DAG-based workflow** (directed acyclic graph). A workflow is a set of tasks connected by explicit dependency edges. Independent tasks may execute in parallel when worker capability, resource, priority, and concurrency policies permit.

The workflow graph defines dependency order; it does not itself guarantee parallel capacity or bypass the Orchestrator's scheduling controls.

## Core rules

- Each workflow instance references a versioned workflow definition and contains task instances plus explicit dependency edges.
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

- Workflow definition serialization format and schema/version migration policy.
- Exact dependency edge types and success predicates beyond the MVP default.
- Conditional routing, runtime graph mutation, loops, dynamic fan-out, and sub-workflows.
- Workflow-level retry, cancellation, and partial-success semantics.
- Maximum graph size, task count, and dependency depth limits.
