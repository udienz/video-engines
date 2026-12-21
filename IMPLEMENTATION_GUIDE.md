# Video Engines — Implementer Guide

- Status: Accepted implementation instructions
- Date: 2026-12-01
- Audience: Human implementers and coding agents (including Claude Code)
- Repository: `udienz/video-engines`
- Purpose: Turn the accepted MVP architecture and decision records into a tested, runnable implementation without silently changing product or architecture decisions.

## 1. Mission and definition of done

Implement the Video Engines MVP as a reliable, single-owner video-production control plane and execution platform. The MVP must be able to accept a production request, create a version-pinned workflow instance, schedule compatible work, execute it on registered workers, persist and validate artifacts, expose progress and failures, run quality-control/approval steps, and hand off publishing only after the configured human approval gate.

This guide authorizes implementation of the documented architecture. It does **not** authorize redefining accepted policies, building speculative future features, or claiming production readiness without evidence.

A feature is complete only when its implementation, automated tests, operational configuration/documentation, and relevant failure/recovery behavior are present. A TODO checkbox or a design document is not evidence that software has been implemented.

## 2. Source-of-truth hierarchy

Before changing code, read the repository README and relevant decision records. Use this precedence:

1. Accepted decision records under `docs/decisions/` govern the relevant MVP behavior.
2. This guide governs implementation order, engineering discipline, and delivery expectations.
3. Service/package READMEs describe local boundaries and should be reconciled with accepted decisions.
4. Older generic text, proposals, examples, and stale comments must not override a newer accepted decision.

In particular, `docs/decisions/mvp-workflow-lifecycle-and-operations.md` refines and supersedes generic retention/cleanup language for MVP: **retain all published workflow-definition versions indefinitely**. Do not implement automatic archival/deletion of published versions.

If two accepted records appear to conflict, stop and report the exact conflict with file/section references. Do not guess, silently choose, or implement both incompatible behaviors.

## 3. Repository boundaries

- `udienz/video-engines` is the operational platform: dashboard/API, orchestration, workers, storage adapters, QC, approval/publishing integrations, deployment, observability, and runbooks.
- Video Engines supports two exclusive ownership paths: Studio owns editorial definitions for `owner = studio`; `udienz/video-editorial` owns the Git catalog for `owner = git`. Studio-owned production must not require a Video Editorial checkout or service.
- Do not copy editorial catalogs or editorial policy into this repository as a competing source of truth. Integrate through explicit versioned contracts/references where needed.
- Do not make `udienz/claude-project` the runtime source of truth; it is legacy/historical context.

Preserve the repository's intended boundaries:
- `apps/`: user-facing dashboard/application.
- `services/`: API and control-plane services, including Orchestrator and Worker Gateway.
- `workers/`: replaceable execution workers grouped by responsibility.
- `packages/`: shared contracts, schemas, clients, and reusable libraries.
- `infrastructure/`: container/deployment/operations definitions.
- `config/`: safe example configuration only; never secrets.
- `docs/`: architecture, decisions, implementation notes, and runbooks.
- `tests/`: unit, integration, contract, recovery, and end-to-end tests.
- `scripts/`: development, migration, validation, and maintenance utilities.

Inspect the existing tree before creating new frameworks, services, or duplicate packages. Extend existing conventions where sound.

## 4. Non-negotiable architecture

### 4.1 Modular monolith and planes

- Start as a modular monolith with explicit domain/module boundaries. Do not split into microservices for the MVP.
- Keep the Control Plane (API, Orchestrator, persistence, scheduling, approvals) logically separate from the Execution Plane (Worker Gateway and workers).
- Long-running rendering, TTS, and media processing must never run inside API request handlers or n8n executions.
- Keep service interfaces and worker contracts provider-neutral where practical.

### 4.2 Authoritative state and dispatch

- PostgreSQL is the operational source of truth for workflow definitions/versions, instances, task state, attempts, leases, worker registration, approvals, audit history, and artifact metadata.
- Dramatiq with Redis is the MVP asynchronous dispatch mechanism. Redis messages are dispatch signals, not authoritative task state or worker assignments.
- The Orchestrator owns lifecycle transitions, dependency evaluation, eligibility, scheduling, retries, cancellation, timeout, lease/fencing policy, and reconciliation.
- Workers must not connect directly to PostgreSQL or Redis. They communicate through the Worker Gateway/API.
- Design for at-least-once message delivery. Handlers must be idempotent and tolerate duplicate, delayed, and reordered dispatch messages.
- Implement a durable dispatch-intent/outbox or an equivalent proven mechanism so a database commit cannot permanently lose a dispatch request. PostgreSQL reconciliation must recover eligible work if Redis or a worker is unavailable.
- Queue messages should be small and versioned (normally task ID plus contract/schema version). Never put media bytes, secrets, mutable workflow state, or machine-specific paths in messages.

### 4.3 Storage and artifacts

- NAS is the durable shared artifact repository.
- Per-node local SSD is workspace, cache, scratch, and temporary staging only.
- Google Drive is off-site backup/archive, not a live render filesystem.
- PostgreSQL stores artifact identity, metadata, references, validation state, and checksums—not media bytes.
- Use provider-neutral artifact IDs/object keys in cross-node contracts. Never expose absolute host paths as artifact identity.
- Workers stage inputs locally, execute, validate outputs, and promote completed outputs to durable NAS storage before reporting success.
- Use SHA-256 or the accepted integrity mechanism consistently. A downstream dependency is satisfied only by a validated, durable artifact reference.
- Never render directly on a mounted cloud drive. NAS outage must be visible in health/admission and must prevent false task success.
- Keep backup encryption keys outside Git. NAS is not its own backup; backup must be independently restorable.

### 4.4 Worker runtime and scheduling

- Docker Compose is the MVP default for Control Plane and workers.
- iGPU workers remain containerized with narrowly scoped device passthrough (for example, only the required render device and permissions). No privileged containers or broad device passthrough.
- Native host workers are documented exceptions only when a demonstrated compatibility requirement cannot be met in the container.
- Validate host driver, container userspace libraries, device permissions, codec/profile, and workload-specific acceleration. Device visibility alone does not prove hardware acceleration.
- Report whether each workload actually used hardware acceleration or CPU fallback.
- Tasks declare required capabilities, optional preferences, resource/storage constraints, and task class. Workers advertise validated capabilities, versions, health/readiness, capacity, and fresh resource observations.
- Required capabilities are hard eligibility gates. Preferences only rank already eligible workers. CPU fallback is permitted only when the task contract explicitly allows it.
- Apply hard per-worker concurrency limits and dynamic resource admission. Telemetry can reduce admission, never override hard limits. Workers also enforce local concurrency immediately before execution.
- If required telemetry is stale or unavailable, do not dispatch resource-sensitive work.
- After hard eligibility, rank candidates using resource headroom, current load, data locality/cache, device suitability, and reliable staging/transfer overhead. Scoring must never override a hard constraint.
- Re-check eligibility on every retry/recovery attempt. Record placement rationale and meaningful rejection reasons.
- Priority orders eligible waiting tasks only. Use bounded aging or an equivalent deterministic anti-starvation mechanism. No preemption in MVP.

### 4.5 Identity and access

- MVP is single-user and single-owner, but preserve a clean boundary for future multi-user support.
- Use the existing `udienz/auth` authentik OIDC service as the identity provider/broker. The application has its own OIDC client and app session; use Authorization Code + PKCE and stable OIDC `sub` as the user key.
- LAN access is firewall-restricted but still requires application authentication. LAN membership is not authentication.
- Remote access uses Cloudflare Tunnel and Cloudflare Access Free as an additional gate, followed by the application's own OIDC session. Do not reuse OIDC client secrets between the application and Cloudflare Access.
- Do not expose public WAN ports or commit secrets. Defer invitations, RBAC, user administration, delegation, per-channel ownership, and approval hierarchy.

## 5. Workflow definition and lifecycle requirements

Implement the workflow contracts exactly as documented in:
- `docs/decisions/mvp-task-dependency-workflow.md`
- `docs/decisions/mvp-workflow-lifecycle-and-operations.md`

The key invariants are:

1. A workflow definition is a schema-versioned canonical JSONB document in PostgreSQL. Relational node/edge projections are derived, transactionally maintained, checksummed, and rebuildable; they are never independently authoritative.
2. Published definition versions are immutable. Editing means creating/updating a draft and publishing a new immutable version.
3. Strict publish validation covers graph acyclicity, unique identifiers, complete references, valid supported edges, required parameters, task contracts, and input/output artifact contracts.
4. A successful strict validation automatically publishes and activates the version for **new** workflow instances in one atomic transaction, including projections and audit metadata. Failed validation leaves the previous active version unchanged. No separate publish approval is required.
5. Each workflow instance is permanently pinned to the exact immutable definition version selected at creation. Publish/rollback affects new instances only. No manual or automatic workflow-instance migration in MVP.
6. The project owner can reactivate a previously published compatible version for new instances. Rollback must pass integrity, schema/migration, strict validation, adapter/contract compatibility, and audit checks. Runtime capacity remains a dispatch-time check.
7. Retain every published definition version indefinitely in PostgreSQL for MVP. Do not automatically archive or delete published versions.
8. Support current workflow schema plus previous two versions (N-2), with sequential, deterministic, forward-only migrations shipped with Orchestrator releases. Preserve the original canonical payload, schema version, immutable ID, and checksum. Unsupported/missing migration chains produce structured HOLD/errors; never silently rewrite or partially migrate.
9. Store normalized representations as immutable, reproducible derived cache records keyed by source version, target schema, and migration-chain fingerprint.
10. Detect projection drift. Block scheduling from questionable projections; rebuild transactionally from canonical JSONB under a version-scoped lock. If rebuild fails, keep work blocked/HOLD and alert.
11. MVP authoring is single-owner/single-editor, one mutable draft per workflow, optimistic concurrency using revision/ETag, and structured validation errors.
12. MVP graph supports static DAGs only: maximum 100 nodes, 500 edges, depth 20; required all-of (AND) dependencies only. Independent ready tasks may run in parallel. Conditional routing, dynamic graph mutation/fan-out, loops, map/reduce, sub-workflows, optional/any-of/failure/skip edges are deferred.
13. A dependency is satisfied only when every predecessor succeeds and promotes its required validated durable artifacts. Start, partial output, cancellation, and HOLD do not satisfy dependencies.
14. Retry is task-scoped. No automatic whole-workflow replay. Explicit workflow cancellation durably fans out cancellation to all nonterminal tasks. Partial branch outputs may be retained but do not make the workflow successful.
15. Workflow success requires every required task to succeed. Derive aggregate workflow status from authoritative task/dependency outcomes; do not let a UI or worker set it independently.

## 6. Task execution lifecycle requirements

Implement task state as durable, auditable transitions in PostgreSQL. At minimum, support the accepted lifecycle states and transitions needed for queued/ready, dispatched/claimed, running, retry/backoff, cancellation requested/cancelled, succeeded, failed, and HOLD. Define and test a single authoritative transition policy; do not allow arbitrary status writes.

- **Leases and fencing:** every claim/attempt has a lease and monotonically changing generation/fencing token. On lease expiry or reassignment, invalidate the old generation before new execution. Reject stale worker results, progress, heartbeat, and artifact promotion.
- **Heartbeat:** heartbeat renews liveness/lease according to central policy. It is distinct from task progress and does not extend the task-class maximum execution timeout.
- **Retries:** bounded automatic retries only for classified transient/safe failures, with central backoff policy. Retry budget exhaustion, fatal/unknown unsafe failures, integrity errors, and repeated systemic failures go to HOLD. Persist structured failure class and reason code; do not infer policy solely from exception text.
- **Recovery:** use a durable validated checkpoint only when the adapter explicitly supports safe resume. Otherwise restart from durable inputs. Local SSD scratch is never assumed to survive node loss.
- **Cancellation:** queued work becomes CANCELLED and is not dispatched. Running work becomes CANCEL_REQUESTED; signal through Worker Gateway. Mark CANCELLED only after worker confirmation or recovery/fencing proves the old execution cannot continue or publish. Cancellation is idempotent and not an automatic retry. Resolve completion/cancel races transactionally; never overwrite a validated completed artifact.
- **Timeout:** every executable task resolves to a centrally configured task-class timeout before dispatch. The execution clock starts at worker claim/execution start, not queue wait or retry backoff. Timeout uses the durable cancel-only protocol and is not automatically retryable.
- **Progress:** report phase/status for every task. Percentage and ETA are optional and must never be fabricated. Heartbeat is separate. Accept progress only for the active attempt/generation; reject stale updates. Persist the latest snapshot and rate-limit or summarize history.
- **HOLD:** HOLD requires human review and an explicit owner/operator action such as retry after correction or cancel. Never silently clear HOLD.

## 7. Implementation sequence

Work in small, reviewable increments. Keep the default branch runnable at each milestone where practical. Do not start by implementing every UI screen or a full media pipeline.

### Milestone 0 — Repository reconnaissance and execution plan

- Inspect the complete repository tree, existing code, conventions, tests, CI, dependency manifests, and all accepted decisions.
- Identify what already exists; do not overwrite working components or create duplicate abstractions.
- Produce a concise implementation plan with milestones, dependency order, risks, and files to be added/changed.
- Confirm any unresolved stack/framework choice against existing repository conventions. If no accepted choice exists and the choice materially affects architecture, propose options and wait for owner approval rather than silently committing to a new stack.
- Add a short implementation status page/roadmap and link it from the root README.

**Exit criteria:** current state and gaps are documented; proposed implementation order is explicit; no unresolved architecture conflict is being hidden.

### Milestone 1 — Project foundation and developer experience

- Establish consistent formatting, linting, static analysis/type checking where applicable, test runner, configuration loading, structured logging, and local developer commands.
- Provide safe `.env.example`/sample config with placeholders only; validate required configuration at startup.
- Establish Docker Compose development topology for PostgreSQL, Redis, API/Orchestrator, Worker Gateway, and one development worker where applicable.
- Add health/readiness endpoints and dependency checks. Readiness must distinguish a running process from a service able to accept work.
- Add CI for formatting/lint, static checks, unit tests, migration checks, and build.

**Exit criteria:** a new developer can follow documented steps to start dependencies, run checks, and boot the minimal services without real secrets.

### Milestone 2 — Database and durable contracts

- Implement PostgreSQL migrations for the logical records and constraints specified by the lifecycle decision: workflow definitions/drafts/versions, node/edge projections, workflow instances, task instances/dependencies, attempts/leases, worker registrations/capabilities, dispatch outbox/intents, artifact metadata, audit events, and normalization cache.
- Use foreign keys, unique/check constraints, transaction boundaries, and indexes for actual access patterns. Enforce published-version immutability in the application and, where justified, at the database boundary.
- Define versioned API/message/artifact schemas in shared packages. Include validation and compatibility tests.
- Implement schema migration registry and fixtures for current plus N-2 workflow schema support. Test determinism, idempotency, checksum preservation, and full migration chains.
- Keep secrets and media bytes out of database rows and Git.

**Exit criteria:** migrations build a clean database; constraints prevent invalid relationships; migration and contract tests pass; canonical workflow payload integrity is verifiable.

### Milestone 3 — Workflow definition and instance engine

- Implement draft CRUD with optimistic concurrency, strict validation, structured errors, and immutable publish/activation.
- Implement canonical JSONB storage, derived node/edge projections, normalized representation cache, checksums, and projection reconciliation/rebuild.
- Implement rollback eligibility and atomic active-version reactivation with append-only audit history.
- Implement static DAG instance materialization with immutable definition-version pinning, all-of dependencies, graph limits, and deterministic dependency evaluation.
- Implement workflow/task aggregate outcomes, task-scoped retry, workflow cancellation fan-out, and partial-outcome semantics.
- Add concurrency tests for simultaneous publish, stale draft edits, rollback vs instance creation, and projection rebuild vs scheduling.

**Exit criteria:** workflow lifecycle invariants are proven by unit and PostgreSQL integration tests; an instance cannot change its pinned definition version.

### Milestone 4 — Orchestrator, dispatch durability, and recovery

- Implement one authoritative task transition/state machine.
- Implement task eligibility: dependencies, priority/aging, worker capability, worker health, hard concurrency, fresh resource telemetry, storage readiness, and runtime/adapter compatibility.
- Implement two-stage worker selection: hard eligibility first, ranking second. Persist placement rationale.
- Implement transactional dispatch intent/outbox (or documented equivalent), Dramatiq dispatch, idempotent consumers, and PostgreSQL reconciliation.
- Implement leases, heartbeat, generation/fencing, timeout, cancel request, retry/backoff, HOLD, and stale-result rejection.
- Ensure broker restart, Orchestrator restart, worker loss, duplicate delivery, and delayed messages cannot lose authoritative state or publish stale results.

**Exit criteria:** fault-injection and integration tests demonstrate recoverability across broker/service/worker interruption and duplicate/out-of-order delivery.

### Milestone 5 — Worker Gateway and worker runtime

- Implement authenticated worker registration, heartbeat, capability reporting, claim/assignment validation, progress, cancellation, artifact handoff, and result reporting through the Worker Gateway/API.
- Workers must never receive authority from a queue message alone; they must validate/claim the assignment through the Gateway.
- Implement local concurrency enforcement and process ownership. A worker may terminate only processes it owns.
- Implement Docker Compose worker images and narrowly scoped iGPU passthrough profiles. Add a documented native-host exception procedure only if a real adapter requires it.
- Provide a worker conformance test suite so new worker implementations can prove contract compliance.
- Report actual acceleration mode and runtime/adapter versions in execution metadata.

**Exit criteria:** a worker can register, become eligible, claim work, execute a test task, report progress, promote a valid artifact, and safely handle cancellation/stale generation.

### Milestone 6 — Artifact Storage Manager and media adapters

- Implement provider-neutral artifact references and NAS storage adapter; keep local SSD workspace/cache separate from durable storage.
- Implement safe staging, atomic promotion, checksums, metadata registration, validation, cleanup of attempt-scoped temporary files, and recovery after interrupted uploads/promotions.
- Implement adapter boundaries for TTS, Remotion rendering, and FFmpeg/media processing. Each adapter declares capabilities, versions, input/output contracts, task class, timeout, progress support, cancellation behavior, and whether checkpoint/resume is safe.
- Treat CPU and iGPU/hardware acceleration as separately validated execution capabilities.
- Add integration tests using small deterministic fixtures; keep representative media fixtures small and appropriately licensed.
- Implement independent encrypted backup/restore procedures for PostgreSQL metadata and NAS artifacts. Test restoration, not merely backup creation.

**Exit criteria:** artifacts are durable, checksummed, addressable without host paths, and never exposed downstream before validation and promotion.

### Milestone 7 — Dashboard, QC, approval, and publishing handoff

- Implement the minimum owner-facing views: jobs/workflows, graph/task state, task detail/logs/progress, worker health/capabilities, artifact references, HOLD/retry/cancel actions, and audit history.
- Show phase/status always; show percentages only when trustworthy; show heartbeat freshness separately.
- Surface structured blocked/HOLD reasons and actionable diagnostics. Do not present a blocked task as running.
- Integrate QC results and the configured human approval gate.
- Publishing adapters may prepare/submit only after explicit approval. Editorial handoff or successful render is not permission to publish automatically; the only exception is in [Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md).
- Keep the UI thin: the Orchestrator/API remains authoritative for every transition.

**Exit criteria:** the owner can understand and operate a complete test workflow and publishing cannot bypass approval.

### Milestone 8 — End-to-end validation and MVP release

- Run an end-to-end workflow through request, version pinning, DAG execution, TTS/render/media processing, durable artifact promotion, QC, human approval, and publishing handoff.
- Run fault scenarios: API/Orchestrator restart, Redis restart, worker crash, lease expiry, duplicate delivery, delayed stale result, NAS outage, disk pressure, unsupported capability, invalid artifact, timeout, cancellation race, retry exhaustion, projection drift, and database restore.
- Benchmark representative CPU-only and iGPU-capable tasks. Tune concurrency, timeout values, resource margins, progress cadence, and selection weights from measured data—not guesses.
- Document deployment, upgrades, backup/restore, incident response, worker onboarding, and recovery runbooks.
- Produce a release checklist with test evidence, known limitations, resource requirements, and rollback procedure.

**Exit criteria:** all critical acceptance tests pass, recovery behavior is demonstrated, backups have been restored successfully in a test, and known limitations are documented. Do not label the system production-ready based only on a successful happy-path demo.

## 8. Required engineering practices

- Prefer small vertical slices: schema + API + worker contract + tests + documentation for one capability at a time.
- Every state-changing operation must have authorization, validation, idempotency/concurrency behavior, and auditability appropriate to its impact.
- Use structured logs with correlation IDs for workflow, task, attempt, worker, and artifact references. Never log secrets or sensitive media content.
- Use explicit error classes/reason codes and stable API error shapes. Avoid parsing human-readable error strings to drive state transitions.
- Treat all network calls, broker delivery, worker results, storage operations, and external integrations as fallible.
- Set bounded timeouts for external calls. Avoid unbounded retries and retry storms.
- Keep migrations forward-only unless an explicitly accepted decision says otherwise. A rollback of application release must not require destructive database downgrade.
- Test transaction boundaries and races, not just individual functions.
- Add observability for queue age, eligible-but-undispatched tasks, lease expiry, retry/HOLD rates, worker capacity, storage health, artifact promotion failures, and reconciliation drift.
- Never put secrets, access tokens, private keys, real user data, or production media in Git or test fixtures.
- Pin dependencies and container images appropriately; document upgrade procedure and known compatibility constraints.
- Update docs and examples in the same change as behavior. Remove or correct stale contradictory guidance when discovered.

## 9. Mandatory acceptance test matrix

At minimum, automated tests must cover:

| Area | Required proof |
|---|---|
| Workflow validation | Cycles, duplicate IDs, dangling edges, unsupported edge types, invalid task/artifact contracts are rejected |
| Publication | Valid publish atomically creates immutable version, projections, audit event, and active pointer; invalid publish changes none of them |
| Version pinning | Existing instances remain pinned after publish and rollback |
| Schema evolution | Current and N-2 definitions normalize deterministically; missing/old schema enters structured HOLD/error without mutating source |
| Projection recovery | Drift blocks scheduling; rebuild is atomic/idempotent; failed rebuild remains blocked |
| DAG execution | All-of dependencies wait for all successful predecessors and validated durable artifacts |
| Dispatch durability | Outbox/reconciliation recovers work after Redis or Orchestrator interruption |
| Delivery semantics | Duplicate, delayed, reordered messages do not duplicate side effects or corrupt state |
| Leases/fencing | Expired generation cannot report success, progress, heartbeat, or promote artifacts |
| Scheduling | Hard capability/resource constraints cannot be overridden by priority or score |
| Fairness | Aging prevents indefinite starvation among continuously eligible tasks |
| Retry/HOLD | Only safe transient failures retry within budget; fatal/unsafe/exhausted failures HOLD |
| Cancellation | Queued and running cancellation follow durable protocol; completion race preserves valid artifact |
| Timeout | Task-class timeout is enforced independently of heartbeat and queue wait |
| Progress | No fabricated percentage; stale-generation updates are rejected |
| Storage | NAS staging/promotion/checksum/integrity and interrupted-operation recovery work |
| Worker security | Worker has no direct DB/Redis credentials and can control only owned processes |
| Approval | Publishing handoff cannot bypass human approval |
| Backup/restore | PostgreSQL metadata and NAS artifact backup can be restored consistently |

## 10. Scope explicitly deferred beyond MVP

Do not implement these unless the owner explicitly reopens scope and accepts a decision:
- Multi-user administration, invitations, RBAC, delegation, per-channel ownership, approval hierarchy.
- Microservices, Kubernetes, distributed cluster orchestration, or a separate workflow engine.
- Workflow-instance migration.
- Dynamic DAG mutation, conditional routing, loops, map/reduce, sub-workflows, arbitrary fan-out.
- Any-of, optional, failure, skip, or soft dependency edges.
- Pause/resume, task preemption, arbitrary remote process control.
- Automatic deletion/archive of published workflow versions.
- Unmeasured autoscaling or speculative scheduling complexity.
- Publishing without the configured human approval gate, except as [Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md) allows.
- Duplicating editorial source-of-truth content in this repository.

## 11. Change-control protocol

If implementation reveals a genuine gap or contradiction:

1. Stop work only on the affected behavior; continue independent work where safe.
2. Write a short issue/proposal with the exact accepted decision references, observed problem, impact, options, and recommendation.
3. Ask the project owner to accept the policy/architecture change before implementing it.
4. After acceptance, update the relevant decision record, this guide if needed, service docs, tests, and TODO/roadmap consistently.
5. Never quietly reinterpret a decision because a different implementation is easier.

Implementation details that do not change externally observable policy (for example, a safe index choice supported by query plans) may be selected by the implementer and documented in the relevant code/ADR notes.

## 12. Handoff/reporting format

At the end of each milestone, report:

- **Completed:** concrete code, migrations, endpoints, adapters, and docs changed.
- **Verification:** exact test/lint/build commands and pass/fail results.
- **Evidence:** relevant test names, migration versions, screenshots/log excerpts where useful (redact secrets).
- **Known gaps:** remaining work and risks; distinguish blocked from merely not started.
- **Decision requests:** only genuine policy/architecture changes requiring owner approval.
- **Next milestone:** the next smallest safe implementation slice.

Do not mark implementation work complete merely because a plan or specification exists. Keep a current implementation roadmap/status page and update it as milestones are verified.

## 13. First instruction to the implementer

Start with **Milestone 0 only**: inspect the repository and produce the implementation plan/status report. Do not immediately generate a large codebase, select unapproved frameworks, or begin broad implementation before reporting the actual repository state and any material unresolved choices. Once the owner approves the plan (or explicitly delegates those choices), proceed milestone by milestone.
