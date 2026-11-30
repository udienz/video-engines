# Video Engines

The production and execution platform for the Video Engine ecosystem.

This repository is **not a Shorts-only renderer**. It is intended to support video production across durations, aspect ratios, content types, rendering engines, and distribution platforms.

## Responsibility

Video Engines owns the operational and technical lifecycle:
- Dashboard and API
- Orchestration and workflow state transitions
- Node registration, worker gateway, scheduling, and execution
- Media processing and rendering integrations
- Artifact Storage Manager and storage-provider adapters
- Quality control, approvals integration, and publishing adapters
- Deployment, observability, backup, and operational runbooks

Editorial definitions and content-development assets belong in `udienz/video-editorial`. Do not duplicate its brand policies, topic catalog, research dossiers, or scripts as a second source of truth.

## Architectural principles

1. **Modular monolith first:** clear domain boundaries before considering microservices.
2. **Control Plane / Execution Plane:** orchestration and state management are separated from worker execution.
3. **PostgreSQL is operational source of truth:** job, task, node, approval, and artifact metadata state lives in the database.
4. **Artifact abstraction:** use provider-neutral artifact IDs and object keys; never expose machine-specific absolute paths in cross-node contracts.
5. **Workers are replaceable:** workers communicate through documented APIs/contracts and do not access PostgreSQL or Redis directly.
6. **Dramatiq + Redis task dispatch:** Dramatiq dispatches asynchronous work through Redis; PostgreSQL remains authoritative for task state, leases, retries, and recovery. Workers never access PostgreSQL or Redis directly. See [MVP Job Queue](docs/decisions/mvp-job-queue.md).
7. **Idempotent and recoverable execution:** leases, heartbeats, fencing/generation, bounded retries, checkpoint/resume when supported, and reconciliation protect distributed work. Fatal, unsafe, repeated, or exhausted failures enter HOLD for human review. See [MVP Worker Failure and Recovery](docs/decisions/mvp-worker-failure-recovery.md).
8. **Human approval:** publishing requires the configured human approval gate.
9. **Hybrid artifact storage:** NAS is the durable shared artifact store; local SSD is per-node workspace/cache/scratch; Google Drive is the off-site backup/archive destination. PostgreSQL stores operational metadata, not media bytes. Do not render directly on a cloud-mounted drive. See [MVP Storage Model](docs/decisions/mvp-storage-model.md).
10. **Platform-neutral core:** duration, aspect ratio, codec, and destination are job/deliverable parameters, not global engine assumptions.
11. **Single-user MVP, multi-user-ready boundary:** one project-owner account authenticated by the existing [`udienz/auth`](https://github.com/udienz/auth) authentik OIDC service. The application uses authentik OIDC on LAN and remote paths; remote access adds Cloudflare Access Free using the same authentik identity provider. LAN is firewall-restricted and is not treated as authentication. Defer user administration, RBAC, invitations, per-channel ownership, delegation, and approval hierarchy. See [MVP Identity and Access Model](docs/decisions/mvp-identity-access-model.md).
12. **Controlled hybrid worker runtime:** Docker Compose is the MVP default for Control Plane and workers. iGPU-capable workers stay containerized with narrowly scoped device passthrough; native host workers are exceptions only for demonstrated compatibility needs. See [MVP Worker Runtime](docs/decisions/mvp-worker-runtime.md).
13. **Capability-based worker scheduling:** tasks declare required capabilities and workers advertise validated capabilities and capacity. The Orchestrator assigns work only to eligible workers; capability scheduling does not prescribe a fixed Redis queue topology. See [MVP Worker Scheduling](docs/decisions/mvp-worker-scheduling.md).
14. **Hybrid resource management:** hard worker concurrency limits are combined with dynamic CPU, memory, and applicable accelerator/device telemetry. Telemetry can restrict admission but never override hard limits. See [MVP Resource Management](docs/decisions/mvp-resource-management.md).

15. **Hybrid worker selection:** after hard capability and resource eligibility checks, the Orchestrator ranks eligible workers using resource headroom, current load, data locality, and device suitability. Scoring never overrides hard constraints. See [MVP Worker Selection Algorithm](docs/decisions/mvp-worker-selection-algorithm.md).

16. **Priority-based scheduling with anti-starvation:** the Orchestrator orders eligible waiting tasks by priority and aging, without bypassing capability/resource gates or preempting running MVP tasks. See [MVP Task Priority and Fairness](docs/decisions/mvp-task-priority-fairness.md).

17. **Cancel-only task control for MVP:** the owner can cancel queued or running tasks; running cancellation is cooperative and durable, and pause/resume is deferred. See [MVP Task Cancellation](docs/decisions/mvp-task-cancellation.md).

18. **Task-class-specific execution timeouts:** each workload class has a centrally configured maximum execution duration tuned through benchmarks; timeout uses the durable cancellation protocol and does not automatically imply retry. See [MVP Task Timeout Policy](docs/decisions/mvp-task-timeout-policy.md).

19. **Hybrid task progress reporting:** phase/status is the baseline; show percentages only when an adapter provides trustworthy progress, with heartbeat reported separately. See [MVP Task Progress Reporting](docs/decisions/mvp-task-progress-reporting.md).

20. **Hybrid workflow serialization, validation, and publishing:** PostgreSQL stores immutable DAG definitions as canonical JSONB plus derived relational node/edge projections; older supported schema versions are automatically normalized through deterministic, versioned migrations without modifying their original immutable payloads. A definition is automatically published and activated as the default for new instances when all strict structural and contract validations pass; publication and active-version update are atomic, and any validation error leaves the previous active version unchanged. The owner can roll back by reactivating a previously published immutable version; existing workflow instances remain pinned. Retain all published definition versions indefinitely in PostgreSQL for MVP; do not automatically archive or delete published versions. Dynamic worker/runtime/resource checks are repeated before dispatch. See [MVP Task Dependency and Workflow](docs/decisions/mvp-task-dependency-workflow.md) and [MVP Workflow Lifecycle and Operations](docs/decisions/mvp-workflow-lifecycle-and-operations.md).

## Repository map

- `apps/`: user-facing applications
- `services/`: API and control-plane services
- `workers/`: execution workers grouped by responsibility
- `packages/`: shared contracts and reusable libraries
- `infrastructure/`: deployment and operations
- `config/`: safe example configuration (never secrets)
- `docs/`: architecture, decisions, workflows, and runbooks
- `tests/`: unit, integration, and end-to-end tests
- `scripts/`: development and maintenance utilities

## Related repository

- Editorial source of truth: [udienz/video-editorial](https://github.com/udienz/video-editorial)

## Status

Repository foundation and architecture are being established. Proposed technologies and deployment choices must be marked as proposals until explicitly accepted.
