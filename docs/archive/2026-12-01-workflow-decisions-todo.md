> **Diarsipkan 2026-12-01.** Semua butir di sini sudah diputuskan dan tercatat di `docs/decisions/mvp-workflow-lifecycle-and-operations.md` dan `docs/decisions/mvp-task-dependency-workflow.md`. Pelacakan tugas pindah ke GitHub milestones dan issues. Jangan dipakai sebagai panduan saat ini. Tautan di bawah tidak dipelihara.

# TODO — Video Engines

All workflow architecture and policy decisions tracked in this initial TODO have been decided and documented. Checked items are accepted decisions or completed specification work; implementation tasks remain governed by the repository roadmap and are not implied to be complete.

## Workflow definition and instance lifecycle

- [x] **Workflow Instance Migration:** immutable pinning for MVP. Each instance remains pinned to its exact definition version for its entire lifecycle; publishing/reactivating versions affects new instances only. Manual and automatic instance migration are out of MVP. See `docs/decisions/mvp-task-dependency-workflow.md`.
- [x] **Rollback eligibility:** reactivate only when payload integrity, supported schema/migration chain, strict validation, task/adapter/artifact/dependency compatibility, and audit metadata pass. Runtime capacity remains a per-dispatch check. See `docs/decisions/mvp-workflow-lifecycle-and-operations.md`.
- [x] **Retention policy parameters:** retain every published definition version indefinitely in PostgreSQL for MVP; no automatic archive/delete. Abandoned unpublished drafts may be cleaned after 30 days with audit. See lifecycle decision.
- [x] **Schema migration support window:** current schema plus previous two versions (N-2), forward-only. Older/unsupported definitions enter structured HOLD; no downgrade or silent rewrite. See lifecycle decision.
- [x] **Normalized representation storage:** immutable PostgreSQL derived cache keyed by source version, target schema, and migration-chain fingerprint; checksummed and reproducible from canonical JSONB. See lifecycle decision.
- [x] **Workflow definition projection recovery:** verify projection source/version/checksum and graph counts; block scheduling on drift; transactionally rebuild under a version lock; alert and HOLD if rebuild fails. See lifecycle decision.
- [x] **Workflow definition authoring and draft collaboration:** single-owner/single-editor MVP, one draft per workflow, optimistic concurrency, structured validation feedback, automatic publish/activation after strict validation. See lifecycle decision.

## Workflow graph semantics and scale

- [x] **Dependency edge types and success predicates:** required all-of (AND) edges only; predecessors must succeed and promote validated durable artifacts. No optional, any-of, failure, conditional, or skip edges in MVP. See lifecycle decision.
- [x] **Workflow-level retry, cancellation, and partial success:** retries remain task-scoped; explicit workflow cancellation fans out durable task cancellation; workflow success requires all required tasks to succeed; partial branch outputs are retained but not reported as success. See lifecycle decision.
- [x] **Graph limits:** maximum 100 task nodes, 500 dependency edges, and dependency depth 20; configurable only with load/recovery testing. See lifecycle decision.
- [x] **Advanced graph features:** conditional routing, dynamic graph mutation/fan-out, loops, map/reduce, sub-workflows, and arbitrary runtime generation deferred beyond MVP until supported by a concrete use case and failure/recovery design. See lifecycle decision.

## Implementation detail follow-ups

- [x] **PostgreSQL logical schema contract:** defined logical records, keys, foreign keys, immutability requirements, and required query indexes. Exact DDL/tuning is implementation work. See lifecycle decision.
- [x] **Schema migration-chain packaging:** migrations ship with Orchestrator releases; sequential registry, stable IDs/checksums, deterministic/idempotent functions, fixture/reproducibility/full-chain tests. See lifecycle decision.
- [x] **Retention/cleanup race and audit contract:** no published-version cleanup in MVP; future cleanup requires row lock, transactional reference re-checks, restrictive FKs, append-only audit, and safe abort conditions. See lifecycle decision.

## Accepted workflow policy summary

- Static DAG, parallel independent ready tasks, and all-of dependencies.
- PostgreSQL canonical source of truth; immutable JSONB definitions and derived relational projections.
- Strict validation automatically publishes and activates atomically; failed validation leaves prior active version unchanged.
- Workflow instances are immutably pinned; no manual/automatic instance migration in MVP.
- Rollback reactivates only a compatible published version for new instances.
- Published versions retained indefinitely in MVP; schema migration support window is N-2.
- Normalized representations are immutable, checksummed PostgreSQL cache records; projections are transactionally rebuildable.
- Single-owner draft authoring; no collaborative editing.
- Workflow retry remains task-scoped; explicit workflow cancellation uses durable task cancellation; partial outcomes are not success.
- Initial graph limits: 100 nodes, 500 edges, depth 20.
- Advanced dynamic graph features are deferred.
