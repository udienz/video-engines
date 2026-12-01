# Workflow Engine

- Status: Implemented in Milestone 3 as a service layer in `ve_orchestrator`
- Decisions: [MVP Workflow Lifecycle and Operations](../decisions/mvp-workflow-lifecycle-and-operations.md), [MVP Task Dependency and Workflow](../decisions/mvp-task-dependency-workflow.md)
- Tables: [Data Model](data-model.md)

The engine turns a draft into an immutable published version, keeps its node/edge projection consistent, rolls back to an earlier version, and creates workflow instances pinned to the active version. What happens to the tasks it creates (state machine, scheduling, dispatch, recovery) is described in [Task Execution](task-execution.md).

## HTTP access

Milestone 3 shipped the engine as Python functions only, because no endpoint may run without authentication. The [Owner API](owner-api.md) now exposes drafts, publish, rollback, and instances behind the owner session.

## Calling convention

Every function takes a SQLAlchemy `Connection` and runs inside the caller's transaction (`with engine.begin() as conn:`). The functions never commit. A change and its audit event therefore commit or roll back together. Errors are `VideoEnginesError` subclasses with a stable `code` (see the tables below).

| Function | Module | What it does |
|---|---|---|
| `create_workflow` | `definitions.authoring` | New workflow identity, owned by the actor's OIDC `sub` |
| `save_draft` | `definitions.authoring` | Create (`expected_revision=None`) or replace the single draft; returns the new revision |
| `validate_draft` | `definitions.authoring` | Full strict validation on demand; returns the issue list |
| `publish_draft` | `definitions.authoring` | Strict validation, then publish and activate atomically |
| `reactivate_version` | `definitions.authoring` | Rollback: make an earlier compatible version active for new instances |
| `check_projection` | `definitions.projection` | Compare the stored projection with the canonical payload |
| `rebuild_projection` | `definitions.projection` | Rebuild a drifted projection under a version lock |
| `create_instance` | `instances` | Materialize an instance of the active version of a workflow |
| `derive_workflow_state` | `instances` | Workflow state from its task states |

## Drafts and publishing

- One mutable draft per workflow. Each save increments `revision`; a save or publish with a stale revision fails with `draft.revision_conflict` and the current revision in `details`.
- Drafts may be incomplete. Only `schema_version` is required to save.
- `publish_draft` locks the workflow row, upgrades the draft to the current schema, and runs the strict validator. On any issue it raises `definition.invalid` with every issue in `details.issues` and writes nothing. On success, one transaction:
  1. inserts the version (next `version_number`, canonical payload, SHA-256, validator version);
  2. writes the projection and the normalization cache row;
  3. moves `active_version_id`;
  4. deletes the draft;
  5. records a `workflow.publish` audit event with the previous and new active version.
- The draft is consumed by publishing, so the next change starts a new draft. The application never edits a published version, and the database trigger rejects it anyway.

## Strict validation

`definitions.validation.validate_definition` returns every problem with a code and a path such as `tasks[1].id`, `edges[0].to`, or `edges[2].artifacts[0]`.

| Code | Meaning |
|---|---|
| `definition.contract_invalid` | Fails the JSON contract (path from the contract error) |
| `definition.schema_unsupported`, `definition.upgrade_step_missing`, `definition.upgrade_invalid` | Cannot be upgraded to the current schema |
| `graph.duplicate_task_id`, `graph.duplicate_edge_id` | ID used twice |
| `graph.unknown_node` | Edge points at a task that does not exist |
| `graph.self_loop`, `graph.duplicate_dependency`, `graph.cycle` | Not a valid all-of DAG |
| `graph.too_many_tasks`, `graph.too_many_edges`, `graph.too_deep` | Over the limits (default 100 tasks, 500 edges, depth 20 in edges; `GraphLimits` makes them configurable) |
| `task.unknown_type`, `task.class_mismatch` | Task type not registered, or a different task class than registered |
| `task.test_type_not_allowed` | Test-only task type outside tests |
| `artifact.duplicate_slot` | Input or output name declared twice on a task |
| `artifact.not_produced`, `artifact.not_consumed` | Edge artifact is not an output of its source or not an input of its target (name, type, and contract version must all match) |
| `artifact.input_unsatisfied`, `artifact.input_ambiguous` | A task input has no source, or more than one |
| `artifact.instance_input_unknown`, `artifact.instance_input_mismatch`, `artifact.instance_input_unused`, `graph.duplicate_instance_input_id` | An [instance input](workflow-instance-assets.md) declaration is wrong |

Every declared task input has exactly one source: an incoming edge, or an [instance input](workflow-instance-assets.md) (schema version 2), which is filled from the assets of the instance.

### Task types

`definitions.task_types.TASK_TYPES` lists the types the engine accepts. `media.transcode` (class `ffmpeg`) and `media.qc` (class `qc`) are done by the [media worker](../../workers/media/README.md). `test.echo` (class `echo`) is a test-only type for running DAGs without media (issue #25), rejected unless the caller passes `allow_test_types=True`.

## Projections and drift

The projection is derived from the normalized definition: one node row per task, one edge row per edge, and a metadata row with the projection version, source checksum, counts, and a content checksum.

`check_projection` reports `ok` or one of: `projection.missing`, `projection.version_mismatch`, `projection.source_mismatch`, `projection.source_checksum_mismatch`, `projection.count_mismatch`, `projection.content_mismatch`, or an upgrade error code when the payload can no longer be normalized.

- A drifted definition cannot start new instances: `create_instance` fails with `definition.projection_unavailable` and the reason. Dispatch skips tasks of a drifted version with reason `definition.projection_unavailable`, and the Orchestrator's reconciliation pass rebuilds the projection by itself (see [Task Execution](task-execution.md)).
- `rebuild_projection` takes an exclusive lock on the version row, deletes and re-inserts the rows, and verifies the result. The task-to-node foreign key is deferred inside that transaction (migration `0002`), so existing instances keep their references. Rebuild is idempotent: a consistent projection is left alone. Because everything happens in one transaction, an interrupted rebuild leaves the previous rows.
- If the payload cannot be normalized, rebuild fails with `projection.rebuild_failed` and the reason, logs an error, and the definition stays blocked.

## Rollback

`reactivate_version` makes an earlier version of the same workflow active. It is refused with `rollback.not_eligible` when the stored payload no longer matches its checksum, fails current strict validation (including unknown task types), or has an inconsistent projection. Otherwise it moves the pointer and records `workflow.reactivate` with the reason. Reactivating the active version is a no-op. Existing instances keep their version.

## Instances

`create_instance` takes a workflow key, the actor, and the request to keep with the instance. [Editorial Intake](editorial-intake.md) calls it for an accepted package; it replaced the temporary `production-request` contract. It:

- takes a shared lock on the workflow row and the active version row, so publish, rollback, and projection rebuild cannot change them while the instance is created;
- refuses when the projection is not consistent;
- pins the instance to the version, the normalized schema version, and the upgrade-chain fingerprint;
- resolves every instance input against the verified assets and pins the artifacts to their task slots, or refuses the instance;
- creates one task per node (`READY` with `ready_at` when it has no predecessor, otherwise `PENDING`) and one all-of dependency per edge with the artifacts it requires;
- records `workflow_instance.create`.

### Workflow state

`derive_workflow_state` computes the workflow state from its task states; nothing sets it independently.

| Condition | State |
|---|---|
| Every task succeeded | `SUCCEEDED` |
| Workflow cancellation requested | `CANCELLED` once every task is terminal, otherwise `CANCEL_REQUESTED` |
| Some task is ready, dispatched, claimed, running, in retry backoff, or being cancelled | `RUNNING` |
| Nothing can progress and a task failed or is on HOLD | `FAILED` |
| Nothing can progress, nothing failed or held (cancelled tasks, or tasks waiting on them) | `BLOCKED` |

The lifecycle decision (section 8) lists HOLD together with unrecoverable failure under `FAILED`. A held task still lets the owner retry it, which moves the workflow back to `RUNNING`.

## Locks at a glance

| Operation | Locks |
|---|---|
| Save draft, publish, rollback | Workflow row, exclusive |
| Projection rebuild | Version row, exclusive |
| Create instance | Workflow row and active version row, shared |

The tests in `tests/integration/test_workflow_concurrency.py` hold one side open and check that the other waits and ends consistent: simultaneous publish, stale draft edits, rollback versus instance creation, and projection rebuild versus instance creation.
