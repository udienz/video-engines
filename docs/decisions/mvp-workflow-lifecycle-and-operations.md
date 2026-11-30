# MVP Workflow Lifecycle and Operations

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Remaining workflow lifecycle, graph semantics, authoring, migration, retention, and operational contracts for the MVP

## 1. Rollback eligibility

A previously published immutable workflow-definition version may be reactivated only when all of the following pass:

- Its canonical payload checksum and immutable version metadata are intact.
- Its schema is supported and its required deterministic migration chain is available.
- The normalized definition passes the current strict structural and static contract validator.
- Every task type, adapter contract, artifact contract, and dependency semantic is recognized by the currently deployed Orchestrator.
- The version is not archived or otherwise unavailable, and its retained audit/compatibility metadata is present.

Reactivation itself changes only the active/default-version pointer and is atomic with its audit event. It does not promise that a worker is currently available. Before each task dispatch, normal runtime checks must find at least one eligible worker and satisfy health, resource, storage, and artifact constraints. If no worker is eligible, tasks remain pending/blocked with a structured reason; do not reject or mutate the definition solely because capacity is temporarily unavailable.

A version that fails compatibility checks cannot be reactivated. The previous active version remains unchanged. No schema downgrade or in-place rewrite is permitted.

## 2. Retention policy

For MVP, retain every published workflow-definition version in PostgreSQL indefinitely. Do not run automatic archival or deletion of published versions in MVP. This intentionally favors reproducibility, rollback safety, and simple operations over storage optimization; workflow definitions are small compared with media artifacts.

- Keep immutable payloads, checksums, schema/version metadata, publication/activation history, rollback audit events, and migration-chain identity.
- Database backup/restore must preserve these records consistently with workflow instances and task history.
- No deletion UI, scheduled cleanup, or archival tier is part of MVP.
- Revisit retention only after measured database growth and a verified archival/restore design exist.

This supersedes the generic possibility of deleting unreferenced versions in the broader reference-based retention rule for the MVP: no published version is automatically deleted.

## 3. Schema migration support window

- The Orchestrator supports the current workflow-definition schema and the two immediately preceding schema versions (a rolling N-2 window).
- Migrations are forward-only, sequential, deterministic, and versioned. Do not support downgrade migrations.
- A definition older than the supported window, or one with a missing migration step, is not executed or silently rewritten. Surface a structured unsupported-schema error and put affected work into HOLD for owner/operator resolution.
- Expanding the support window requires explicit compatibility tests and retention of every migration step needed by protected definitions/instances.
- The original published JSONB payload, original schema version, immutable definition-version ID, and checksum remain unchanged.

## 4. Normalized representation storage

Persist normalized representations in PostgreSQL as derived, immutable cache records keyed by source definition-version ID, target schema version, and migration-chain fingerprint.

Each cache record stores the normalized payload, source checksum, target schema version, migration-chain identity, normalized checksum, and creation metadata. Create the record atomically after the complete migration and validation chain succeeds. Use a uniqueness constraint on the cache key so concurrent normalization converges on one canonical result.

The original canonical JSONB remains authoritative. Cache records can be discarded and deterministically rebuilt from the original payload and recorded migration chain; they must never be edited independently. A checksum/key mismatch invalidates the cache and triggers rebuild or a structured HOLD/error, never best-effort execution.

## 5. Projection recovery and drift handling

Relational node/edge projections are derived from the canonical normalized definition and are never independently editable.

- Validate projection version, source definition ID/checksum, expected node/edge counts, and deterministic content checksum.
- Check consistency during definition materialization and through a periodic Orchestrator reconciliation pass.
- If a projection is missing or inconsistent, mark that definition unavailable for new scheduling and do not dispatch tasks from the questionable projection.
- Rebuild projections transactionally from the canonical definition while holding a definition-version-scoped lock; publish the rebuilt projection only when the complete rebuild passes validation.
- If rebuild fails, retain the canonical definition, keep affected work blocked/HOLD with a structured reason, and emit an operational alert. Never repair by editing the JSONB source to match a projection.
- Reconciliation is idempotent and safe to repeat after interruption.

## 6. Definition authoring and draft collaboration

MVP authoring is single-owner and single-editor; collaborative editing, comments, branching, and multi-user review are out of scope.

- Provide a dashboard/API path to create and edit a draft definition.
- Permit at most one mutable draft per workflow at a time.
- Use optimistic concurrency with a monotonically increasing draft revision/ETag; reject stale updates with a conflict response rather than overwriting newer edits.
- Validate drafts on demand and automatically run the full strict validator on publish.
- Successful strict validation automatically publishes and activates the immutable version atomically, as already decided. No separate approval gate is introduced.
- Return structured validation errors with stable error codes and node/edge/field paths.
- Only the project owner/trusted administrative API may create, edit, or publish definitions. Workers cannot do so.

## 7. Dependency edge semantics and task success

MVP supports only required all-of (AND) dependencies:

- A task with multiple incoming dependency edges waits until every predecessor has succeeded.
- Each edge may declare required artifact names/types and contract versions expected from its predecessor.
- No any-of, optional, failure, conditional, skip, or soft dependency edges in MVP.
- A predecessor satisfies an edge only after its task reaches SUCCEEDED and every required output artifact has passed validation, been promoted to durable storage, and has a stable artifact reference.
- Task start, intermediate output, partial output, cancellation, and HOLD do not satisfy dependencies.
- A task with no incoming edges is dependency-ready immediately, subject to normal scheduling gates.
- Join nodes use the same all-of rule; no special join primitive is needed.

## 8. Workflow-level failure, retry, cancellation, and partial outcomes

- Retry remains task-scoped and follows the accepted bounded retry/HOLD policy. There is no automatic whole-workflow replay in MVP.
- An owner may explicitly retry a failed/HOLD task after correction. Re-run only that task and any downstream tasks explicitly invalidated by changed outputs; preserve unaffected successful tasks and record the operator action and artifact lineage.
- Workflow status is derived from its task states, not independently guessed: RUNNING while executable work is active; BLOCKED when no task can proceed due to unresolved prerequisites/runtime constraints; SUCCEEDED only when all required tasks succeed; FAILED when required work reaches an unrecoverable failure/HOLD and no permitted recovery is active; CANCELLED only after explicit workflow cancellation is fully confirmed/fenced.
- Partial outputs from successful branches remain retained and inspectable, but a workflow with any required failed, held, or cancelled branch is not reported as successful. Expose a partial outcome summary in the dashboard; do not introduce a separate successful-partial terminal state in MVP.
- Explicit workflow cancellation fans out the existing durable task-cancellation protocol to all nonterminal tasks. Already succeeded tasks and validated artifacts remain intact. Mark the workflow CANCELLED only after every requested running task is confirmed stopped or fenced and every queued task is prevented from dispatch. Cancellation is idempotent.
- Cancellation is not retry. A cancelled workflow requires an explicit new workflow instance to run again.

## 9. Graph size limits

Set conservative, configurable MVP validation limits:

- Maximum 100 task nodes per workflow definition.
- Maximum 500 dependency edges per workflow definition.
- Maximum dependency depth 20 (longest path measured in edges).

Reject a draft at strict validation when any limit is exceeded and return a structured limit error. Limits are configuration-controlled, but raising them requires load/recovery testing and must not be changed silently for an already published immutable version. These are initial safety limits, not performance guarantees.

## 10. Advanced graph features

Defer conditional routing, dynamic graph mutation, loops, dynamic fan-out/map-reduce, sub-workflows, and arbitrary runtime task generation beyond MVP. Reconsider only when a concrete production workflow cannot be expressed safely as a static DAG and there is a documented use case, resource model, failure semantics, and migration/recovery plan. Do not emulate these features through undocumented worker-side branching.

## 11. PostgreSQL logical schema contract

The implementation must provide the following logical records (physical table names may follow repository naming conventions):

- workflow_definition: stable workflow identity, owner, display metadata, and active-version pointer.
- workflow_definition_version: immutable canonical JSONB payload, schema version, definition version identity, payload checksum, publication metadata, and lifecycle timestamps.
- workflow_version_node: derived node projection keyed by definition version and stable node ID.
- workflow_version_edge: derived dependency projection keyed by definition version and stable edge ID, with source/target node IDs and artifact contract metadata.
- workflow_instance: instance ID, workflow ID, pinned immutable definition-version ID, normalized schema/migration identity, lifecycle state, and timestamps.
- task_instance: task ID, workflow-instance ID, stable definition node ID, attempt/generation, task state, lease/progress references, and artifact outcome references.
- task_dependency: materialized dependency edges between task instances and their required predecessor completion/artifact conditions.
- workflow_audit_event: append-only actor/action/time/reason and before/after version/state references for publish, activation, rollback, retry, cancellation, and administrative resolution.
- workflow_definition_normalization: immutable derived normalized payload/cache with source checksum, target schema, migration-chain fingerprint, and normalized checksum.

Required integrity and query constraints:

- Primary keys on stable IDs; unique (workflow ID, version number), unique (definition version ID, node ID), unique (definition version ID, edge ID), and unique normalization cache key.
- Foreign keys from instances to immutable definition versions; task/dependency rows to their parent instances/tasks; projection rows to definition versions.
- Enforce immutability of published canonical payloads at the application/service boundary and, where practical, with database permissions/triggers.
- Index active-version lookup, workflow-instance lookup by pinned definition version and state, task readiness/state, dependency predecessor/successor lookup, and audit events by entity/time.
- Keep PostgreSQL transactions authoritative for publishing, activation, instance pinning, dependency transitions, cancellation, and audit event creation. Exact SQL DDL and index tuning are implementation work, not a separate policy decision.

## 12. Migration-chain packaging and test contract

- Package migration steps with the Orchestrator release; do not download or execute arbitrary migration plugins at runtime.
- Maintain an explicit registry mapping each source schema version to one deterministic next-version migration. Apply the chain in ascending order until the current schema is reached.
- Each migration has a stable ID, source/target schema versions, code/package version, and checksum. Record the ordered chain fingerprint with every normalized result and workflow instance materialization.
- Migration functions are pure with respect to external systems, deterministic for identical input, and idempotent. They must not access network services, workers, media files, or mutable application state.
- Test every step with fixtures, expected normalized output, checksum/reproducibility tests, idempotency tests, and compatibility tests against strict validation. Test full chains from every supported source schema.
- A release may remove an old migration only when no retained definition/instance, rollback target, audit, or recovery requirement needs it. Given MVP indefinite definition retention, keep the supported migration chain available for all retained schema versions or explicitly mark old definitions unsupported and HOLD them; never silently discard migration code.
- Backup/restore tests must prove that original definitions, migration metadata, and normalized cache can be restored or deterministically rebuilt.

## 13. Retention, cleanup race, and audit contract

There is no automatic published-version cleanup in MVP. Draft cleanup may remove abandoned unpublished drafts after a configurable 30-day inactivity period, with an audit event; drafts are not runtime references.

If published-version cleanup is introduced in a future decision, it must:
- Acquire a transaction-scoped lock on the definition-version row.
- Re-check all active/historical instance, active pointer, rollback, audit, recovery, and retention references inside the same transaction.
- Mark the version as pending deletion before removing dependent projections/cache, and require a second reference check before final deletion.
- Use foreign keys/restrict semantics so a new reference cannot race with deletion.
- Record actor/system identity, timestamp, version ID, checksum, reason, and cleanup result in append-only audit history.
- Abort safely on lock timeout, reference uncertainty, backup/restore activity, or audit-write failure.

## Consequences

### Benefits
- Existing workflow instances remain reproducible and are insulated from definition changes.
- Rollback, schema compatibility, graph semantics, and failure outcomes are explicit and auditable.
- MVP avoids premature collaborative authoring, dynamic graph execution, and destructive retention automation.

### Trade-offs
- Published definition storage grows over time because MVP retains versions indefinitely.
- The Orchestrator must implement normalization, projection reconciliation, and explicit workflow-level cancellation/failure aggregation.
- Conservative graph limits and all-of dependencies may require more workflow instances or manual orchestration for complex pipelines.
