# decisions

Decision records with proposed/accepted/rejected/superseded status, context, consequences and date.

- [MVP Identity and Access Model](mvp-identity-access-model.md): accepted single-user MVP with an extensible boundary for future multi-user support.
- [Temporary VPS Access](mvp-temporary-vps-access.md): accepted temporary exception: until the mini PC is ready, the owner API on a VPS is protected by the application login alone, without Cloudflare Access.
- [MVP Storage Model](mvp-storage-model.md): accepted hybrid storage: NAS durable artifact store, local SSD workspace/scratch, Google Drive off-site backup.
- [MVP Job Queue and Task Dispatch](mvp-job-queue.md): accepted Dramatiq + Redis dispatch with PostgreSQL as the authoritative task ledger.
- [MVP Worker Runtime](mvp-worker-runtime.md): accepted controlled hybrid runtime: Docker default, iGPU device passthrough for selected containers, native only by exception.
- [MVP Worker Scheduling](mvp-worker-scheduling.md): accepted capability-based task-to-worker selection.
- [MVP Resource Management](mvp-resource-management.md): accepted hybrid policy combining hard concurrency limits with dynamic resource-aware admission.
- [MVP Worker Failure and Recovery](mvp-worker-failure-recovery.md): accepted bounded automatic retries; fatal, repeated, or exhausted failures enter HOLD for human review.
- [MVP Worker Selection Algorithm](mvp-worker-selection-algorithm.md): accepted hybrid scoring among eligible workers, combining capacity, load, data locality, and device suitability.
- [MVP Task Priority and Fairness](mvp-task-priority-fairness.md): accepted priority-based scheduling with anti-starvation and non-preemptive MVP execution.
- [MVP Task Cancellation](mvp-task-cancellation.md): accepted cancel-only task control for MVP; pause/resume deferred.
- [MVP Task Timeout Policy](mvp-task-timeout-policy.md): accepted task-class-specific execution timeouts, benchmark-tuned; exact values deferred.
- [MVP Task Progress Reporting](mvp-task-progress-reporting.md): accepted hybrid reporting: phase-based baseline, optional trustworthy percentage, heartbeat, and status.
- [MVP Task Dependency and Workflow](mvp-task-dependency-workflow.md): accepted database-first versioned DAG workflows with canonical JSONB definitions and derived relational node/edge projections; automatic deterministic schema migration for older supported definitions while preserving immutable source payloads; automatic atomic publishing and activation as the default version for new instances after successful strict validation; owner-controlled rollback reactivates a previously published immutable version for new instances; reference-based retention protects versions needed by workflow instances, rollback, audit, and recovery, with runtime checks before dispatch.
- [MVP Implementation Stack and Delivery Conventions](mvp-implementation-stack.md): accepted Python/FastAPI/SQLAlchemy/Alembic backend, React/Vite/TypeScript dashboard (from Milestone 7), uv workspace, JSON Schema 2020-12 contracts, BFF session model, deferred intake, configurable defaults for deferred values, one branch and draft PR per milestone.
- [MVP Dispatch Agent](mvp-dispatch-agent.md): accepted per-node dispatch agent as the only Dramatiq consumer on a node; worker adapters hold no Redis or PostgreSQL credentials and still claim through the Worker Gateway.
- [MVP Workflow Lifecycle and Operations](mvp-workflow-lifecycle-and-operations.md): accepted rollback eligibility, indefinite MVP definition retention, N-2 schema support, normalized-definition caching, projection recovery, single-owner authoring, all-of dependency semantics, workflow failure/cancellation aggregation, graph limits, migration-chain packaging, and cleanup/audit safeguards.
- [MVP Secret Handling](mvp-secret-handling.md): accepted file-based secrets generated automatically (`make secrets`), owned by the container user, mounted only where needed; no secrets in environment variables.
- [MVP LAN Ingress](mvp-lan-ingress.md): accepted Caddy with its internal certificate authority for HTTPS on the LAN, automatic issuance and renewal, one certificate trust step per device.
- [MVP Hardware Discovery](mvp-hardware-discovery.md): accepted automatic discovery: workers profile themselves and probe iGPU acceleration at startup; the NAS is a mount path.
- [MVP HOLD Notifications](mvp-hold-notifications.md): accepted notification table written with the HOLD transition, pluggable senders, Telegram first.
- [MVP Observability](mvp-observability.md): accepted Prometheus-format `/metrics` on every service; after Milestone 4 we chose to add no collection stack yet.
- [MVP Editorial Intake](mvp-editorial-intake.md): accepted editorial boundary and automatic service-to-service intake from `video-editorial`.
- [MVP Execution Defaults](mvp-execution-defaults.md): accepted starting values for heartbeat, lease, retry, priority aging, concurrency, timeouts, and ranking weights; all configurable, replaced by measurements in Milestone 8.
- [MVP Worker Transport, Dispatch Queues, and Worker Credentials](mvp-worker-transport-and-credentials.md): accepted long-poll from workers to the per-node agent, signal-only agent, one queue and one Redis account per node, per-worker enrolled tokens stored hashed.
- [Automatic Private Publishing](mvp-automatic-private-publishing.md): accepted upload without a per-video approval as private only; public, unlisted, and scheduled still need the owner; not implemented yet.
- [Intake Reachable from Outside](mvp-public-intake.md): accepted opt-in nginx forwarding of intake and asset upload, behind the submitter token and rate limits, so the cloud scheduler can send packages.
- [MVP Publishing Destinations](mvp-publishing-destinations.md): accepted brand-to-destination routing for YouTube (two channels), Instagram Reels, and TikTok; destinations in the database and dashboard, platform tokens encrypted in the database, readiness check before approval, no match means HOLD; the YouTube adapter is built (not yet run against YouTube), Instagram and TikTok are not.
- [MVP Managed Configuration](mvp-managed-configuration.md): accepted split of configuration: bootstrap secrets stay files, service credentials and settings move to the database and dashboard (database wins), restic password entered in the dashboard with a required copy outside the database; `VE_EXEC_*` values, key rotation, and the restic copy are built.
- [MVP Footage Resolution](mvp-footage-resolution.md): proposed: the engine searches, picks, and downloads stock photos before render (video clips in a second phase), by rules in the handoff, with Pexels and Pixabay keys in the dashboard; failure means HOLD; narrows the editorial boundary.
