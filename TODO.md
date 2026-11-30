# TODO — Video Engines

This file tracks decisions and design questions that are still open. Accepted decisions belong in `docs/decisions/`; move an item out of this list when it is decided and documented.

## Workflow definition and instance lifecycle

- [x] **Workflow Instance Migration — decided: immutable pinning for MVP.** Each instance remains pinned to its exact definition version for its entire lifecycle; publishing/reactivating versions affects new instances only. Manual and automatic instance migration are out of MVP. See `docs/decisions/mvp-task-dependency-workflow.md`.
- [ ] **Rollback eligibility:** define compatibility checks and safeguards before reactivating an older definition (for example, supported schema/migrator availability and current runtime compatibility).
- [ ] **Retention policy parameters:** choose the retention period for unreferenced versions, archival format/location, cleanup cadence, and deletion authorization. Reference-based protection is already accepted.
- [ ] **Schema migration support window:** define which historical schema versions remain automatically migratable and how unsupported versions are handled operationally.
- [ ] **Normalized representation storage:** decide whether migrated/normalized definitions are cached, persisted, or regenerated on demand, including invalidation and integrity rules.
- [ ] **Workflow definition projection recovery:** specify rebuild/reconciliation procedure, drift detection behavior, and operational recovery controls.
- [ ] **Workflow definition authoring and draft collaboration:** define authoring UX, draft ownership/concurrency, and validation feedback.

## Workflow graph semantics and scale

- [ ] **Dependency edge types and success predicates:** define supported edge semantics and task completion predicates beyond the MVP default.
- [ ] **Workflow-level retry, cancellation, and partial success:** define how failures, cancellation, and partially completed DAGs are resolved at workflow scope.
- [ ] **Graph limits:** set maximum workflow graph size, task count, and dependency depth.
- [ ] **Advanced graph features:** decide when conditional routing, dynamic task generation/fan-out, map/reduce, loops, and sub-workflows are justified.

## Implementation detail follow-ups

- [ ] Define PostgreSQL tables, columns, constraints, and indexes for immutable definitions, version metadata, active-version pointers, relational projections, and instance pinning.
- [ ] Define schema migration-chain packaging, ordering, test strategy, and reproducibility metadata.
- [ ] Define retention/cleanup race handling and audit events in the implementation contract.

## Current accepted workflow policies

- DAG-based static workflows for MVP; independent ready tasks may run in parallel subject to Orchestrator scheduling.
- PostgreSQL is authoritative; canonical immutable definition JSONB with derived, rebuildable relational node/edge projections.
- Strict validation automatically publishes and activates a version atomically; validation failure leaves the prior active version unchanged.
- Owner rollback reactivates a previously published immutable version for new instances only.
- Reference-based retention protects versions required by workflow instances, rollback, audit, and recovery.
- Older supported definition schemas are automatically migrated through deterministic, versioned migrations without modifying the original immutable payload.
- Workflow instances remain immutably pinned to their creation-time definition version; no manual or automatic instance migration in MVP.
