# Infrastructure

Deployment and operations assets. Keep secrets external and document network exposure, backup, restore, and maintenance procedures.

- [`compose/`](compose/): Docker Compose definitions.
- [`backup/`](backup/): backup and restore approach.
- [`monitoring/`](monitoring/): observability.
- [`networking/`](networking/): ingress and network exposure.
- [`docker/`](docker/README.md): image definitions.
- [`caddy/`](caddy/README.md): ingress configuration.

## Dashboard network exposure

- Trusted LAN clients use the dashboard's internal address directly; restrict this route to an explicitly defined trusted subnet/VLAN using firewall rules.
- Remote clients use Cloudflare Tunnel and Cloudflare Access Free, configured with the existing `udienz/auth` authentik OIDC provider.
- The Video Engines application uses a separate OIDC client registered in authentik for both LAN and remote application sessions.
- Register a distinct OIDC client in authentik for Cloudflare Access; never reuse the Video Engines application's client secret.
- Do not create public WAN port-forwarding rules to the dashboard or API origin.
- Authentication is required on both paths through the existing authentik service. LAN membership alone is not authorization. Remote access additionally passes Cloudflare Access; the app's own OIDC session remains required.
- See [MVP Identity and Access Model](../docs/decisions/mvp-identity-access-model.md) and [udienz/auth](https://github.com/udienz/auth).

## Artifact storage and backup

- NAS is the durable shared repository for persisted production artifacts; local SSD is used for per-node workspace, cache, and scratch.
- Google Drive is the off-site backup/archive destination, not a live render filesystem.
- PostgreSQL stores operational metadata and artifact references, not media bytes.
- Keep NAS services private to the trusted homelab network. Backups must be independently recoverable and restore-tested.
- See [MVP Storage Model](../docs/decisions/mvp-storage-model.md).

## Task queue infrastructure

- Run Redis as an internal-only service for the Dramatiq broker; do not expose it to the public internet.
- Dramatiq workers consume dispatched tasks; PostgreSQL remains the authoritative task/workflow ledger.
- Redis persistence is useful for broker recovery but does not replace PostgreSQL-backed reconciliation and task recovery.
- Keep broker credentials and connection settings in deployment secrets/configuration, never in Git.
- See [MVP Job Queue and Task Dispatch](../docs/decisions/mvp-job-queue.md).

## Worker runtime and hardware access

- Docker Compose is the MVP default deployment mechanism for Control Plane services and workers.
- Intel iGPU-capable workers remain containerized and receive narrowly scoped device passthrough for only the required device nodes and permissions.
- Host driver availability, render-node permissions, container userspace libraries, and workload-specific codec support must be validated on each target node.
- Do not use privileged containers or broad `/dev` passthrough as a convenience.
- Keep CPU fallback available where practical and report whether a task actually used hardware acceleration.
- Native host workers are allowed only as documented exceptions when a demonstrated compatibility requirement cannot be met reliably in Docker.
- See [MVP Worker Runtime](../docs/decisions/mvp-worker-runtime.md).

### Container privileges

Every service in `compose.dev.yaml`, which the other topologies build on, drops all Linux capabilities and sets `no-new-privileges`. The exceptions are in the file: PostgreSQL, Redis and the `enroll-*` services start as root and keep only what they need to take ownership of files and change user, and the ingress keeps `NET_BIND_SERVICE` for port 443. A new service starts with `<<: *confined`; add a capability only with a comment that says which action failed without it. `compose.dell-node.yaml` and `compose.rustfs.yaml` stand alone and do not have this yet.

## Worker scheduling

- Tasks declare required capabilities and optional preferences; workers advertise validated capabilities, health/readiness, and available capacity.
- The Orchestrator makes the authoritative eligibility and assignment decision; workers claim tasks through the Worker Gateway/API.
- A worker missing any required capability is ineligible. CPU fallback is allowed only when the task explicitly permits it.
- Do not assume capability scheduling requires one Redis queue per capability; queue topology remains a separate decision.
- See [MVP Worker Scheduling](../docs/decisions/mvp-worker-scheduling.md).

## Resource management

- Use hard concurrency limits per worker and, where necessary, per workload class or exclusive accelerator/device.
- Combine hard limits with dynamic resource-aware admission using CPU, effective container memory, active slots, accelerator/device use where measurable, and telemetry freshness.
- Telemetry can restrict admission but cannot override hard concurrency limits.
- Enforce safety both in the Orchestrator and locally in the worker; stale/missing telemetry must not be interpreted as free capacity.
- Keep exact thresholds, concurrency numbers, and sampling intervals configurable and defer them until workload benchmarking.
- See [MVP Resource Management](../docs/decisions/mvp-resource-management.md).

## Worker failure and recovery

- Recover interrupted tasks through PostgreSQL-authoritative lease expiry, fencing/generation checks, and reconciliation.
- Automatically retry eligible transient failures within bounded task-class retry budgets.
- Use checkpoint/resume only where the execution adapter provides a durable, validated, compatible checkpoint; otherwise restart from durable inputs.
- Persist recovery-critical checkpoints and final artifacts to NAS. Local SSD scratch is not durable across node loss.
- Use attempt-scoped temporary outputs and promote only complete, integrity-checked artifacts. Reject late results from stale worker generations.
- Fatal, unsafe unknown, systemic repeated, and retry-budget-exhausted failures enter `HOLD` for human review.
- See [MVP Worker Failure and Recovery](../docs/decisions/mvp-worker-failure-recovery.md).

## Worker selection

- First filter workers by required validated capabilities, health/readiness, lease eligibility, hard concurrency, resource admission, and mandatory storage/runtime constraints.
- Rank only eligible workers using resource headroom, current load, data locality, device suitability, and expected transfer/staging overhead where measurable.
- Scoring cannot override hard eligibility. Required iGPU tasks must not be assigned to CPU-only workers unless the task contract explicitly permits fallback.
- Local cache is not durable truth; verify artifact identity/version/integrity and stage authoritative artifacts from NAS when needed.
- Keep scoring explainable; record placement factors and rejected-candidate reasons. Defer exact weights until benchmarking.
- See [MVP Worker Selection Algorithm](../docs/decisions/mvp-worker-selection-algorithm.md).

## Task priority and fairness

- PostgreSQL stores durable task priority and relevant scheduling timestamps; the Orchestrator owns effective priority, aging, and dispatch order.
- Use priority-based ordering with anti-starvation for ready/eligible waiting tasks. Preserve stable ordering among equal effective priorities.
- Priority cannot override capability matching, worker health, leases, hard concurrency, or dynamic resource admission.
- MVP priority is non-preemptive; do not interrupt active renders merely because a higher-priority task arrives.
- Dramatiq queue delivery order is not the source of truth for priority/fairness. Exact broker topology and aging parameters remain deferred.
- See [MVP Task Priority and Fairness](../docs/decisions/mvp-task-priority-fairness.md).

## Task cancellation

- Persist cancellation requests and task state in PostgreSQL; do not treat deletion of a broker message as cancellation of a running task.
- Signal running workers through the Worker Gateway/API and retain `CANCEL_REQUESTED` until termination is confirmed or recovery/fencing proves the old execution cannot continue.
- Keep cancellation idempotent and reject late results from cancelled/stale generations.
- Do not promote partial outputs from cancelled attempts. Do not release execution capacity until the worker has stopped or the old generation is safely fenced.
- MVP supports cancel only; pause/resume and priority preemption are deferred.
- See [MVP Task Cancellation](../docs/decisions/mvp-task-cancellation.md).

## Task timeout policy

- Configure maximum execution duration centrally by task class, with initial values established by representative workload benchmarks.
- Keep execution timeout distinct from queue wait, retry backoff, heartbeat/lease expiry, and user-requested cancellation.
- A timeout must trigger the durable cancel-only protocol; retain the request until termination is confirmed or recovery/fencing establishes that the old execution cannot publish.
- Record timeout policy version, execution start/deadline, elapsed time, task class, worker, and termination outcome in operational state/diagnostics.
- Do not treat timeout as an unconditional retry or promote partial outputs from timed-out attempts.
- See [MVP Task Timeout Policy](../docs/decisions/mvp-task-timeout-policy.md).

## Task progress and heartbeat reporting

- Treat PostgreSQL as the source of truth for task lifecycle state and the latest accepted progress snapshot.
- Use phase/status as the baseline; show numeric progress only when the worker adapter provides a trustworthy signal.
- Keep heartbeat/lease liveness separate from progress. A task can be alive without percentage movement; progress events do not substitute for heartbeat renewal.
- Authenticate worker updates and bind them to the active task attempt/generation; reject stale-generation updates.
- Rate-limit or summarize progress history rather than retaining unbounded high-frequency events.
- Expose stale heartbeat/reporting separately from lack of measurable progress.
- See [MVP Task Progress Reporting](../docs/decisions/mvp-task-progress-reporting.md).

## Task dependency and workflow model

- Persist each immutable canonical workflow definition as JSONB in PostgreSQL, with derived relational projections for nodes and dependency edges to support queries and scheduling. Keep projections rebuildable from JSONB and never independently editable. Publish the definition and projections atomically; new workflow instances pin a published version, and published versions are never edited in place. Include canonical definitions, version metadata, projection-recovery capability, and migration-chain/version metadata required to reproduce normalized definitions in database backup/restore planning. Untuk MVP, semua versi definisi workflow yang sudah dipublikasikan dipertahankan tanpa batas waktu di PostgreSQL. Jangan mengarsipkan atau menghapus versi tersebut secara otomatis. Aturan ini mengikuti [MVP Workflow Lifecycle and Operations](../docs/decisions/mvp-workflow-lifecycle-and-operations.md) dan mengesampingkan teks retensi generik yang lebih lama. Git files are not the runtime source of truth.
- Use validated acyclic DAGs. Strictly validate complete graph structure and static task/input/output contracts before publication. Automatically publish and activate the version as the default for new instances atomically once all checks pass; reject the entire version if any check fails, leaving the previous active version unchanged. No separate manual approval or activation step is required. The owner can roll back by atomically reactivating a previously published immutable version for new instances; preserve audit history and do not alter existing instances. Revalidate dynamic worker capability/version, runtime compatibility, health, resource admission, and storage/artifact availability before each dispatch. The Orchestrator owns both validation stages, dependency readiness, and workflow state transitions.
- Independent ready tasks may run concurrently, subject to priority, worker capability, health, concurrency, and resource-admission policies.
- Downstream tasks consume validated durable artifact references; local cache is not the dependency source of truth.
- Failed, HOLD, or cancelled prerequisites must not be treated as successful dependencies. Do not dispatch blocked descendants.
- MVP uses static DAGs; conditional routing, loops, runtime graph mutation, dynamic fan-out, and sub-workflows are deferred.
- See [MVP Task Dependency and Workflow](../docs/decisions/mvp-task-dependency-workflow.md).
