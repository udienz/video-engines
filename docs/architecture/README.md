# architecture

Control Plane/Execution Plane, service boundaries, worker communication, artifact lifecycle and recovery design.

## Documents

- [Prinsip arsitektur](principles.md): the twenty rules the design follows.
- [Ringkasan Eksekutif Produksi Video](video-production-executive.md): gambaran bagi pembaca dan pengambil keputusan.
- [Peta Arsitektur Produksi Video](video-production-overview.md): alur end-to-end, batas modul dan prinsip coding.
- [Alur Produksi per Tahap](video-production-stages.md): kontrak, input/output dan aturan implementasi tiap tahap.
- [Data Model](data-model.md): PostgreSQL tables, constraints, and the rules enforced by triggers.
- [Settings reference](settings-reference.md): every dashboard setting with its kind and accepted values, generated from the code (`scripts/gen_settings_doc.py`).
- [Workflow Engine](workflow-engine.md): drafts, strict validation, publish, rollback, projections, and instance creation.
- [Workflow Instance Asset Inputs](workflow-instance-assets.md): task inputs filled from the assets of an accepted package (definition schema 2).
- [Quality Control, Approval, and Publishing Handoff](qc-and-approval.md): QC results, the human approval gate, and why it cannot be bypassed.
- [Inventory](inventory.md): the register of Videos known to the engine and their timelines, including Studio-owned records and Git producer packages.
- [Owner API](owner-api.md): routes for authoring, operations, review, and approval.
- [Publishing Adapters](publishing-adapters.md): what YouTube, Instagram Reels, and TikTok ask of an uploader, and how an adapter would fit. Proposed; none is built.
- [Task Execution](task-execution.md): task state machine, attempts with leases and fencing, scheduling, dispatch outbox, recovery, notifications, and metrics.
- [Worker Gateway](worker-gateway.md): the authenticated protocol workers use to register, claim, run, report, and hand off artifacts.
- [Artifact Storage](artifact-storage.md): the store's layout and access, verified promotion, recovery, and readiness.
- [Editorial Intake](editorial-intake.md): how approved packages and their assets enter the engine.
- [Media Protection](media-protection.md): the shared logo, the fingerprint, the description footer, and one approval for the planned targets.
- [Video Finality](video-finality.md): a video is final at its first upload to its brand's YouTube channel; what that refuses.
- [Render Bundle](render-bundle.md): the single asset that carries the script, scene plan, and pictures of a package the engine renders.
- [Automatic Private Handoff](automatic-private-handoff.md): proposed design for uploading as private without a per-video approval (#169).
- [Dispatch Agent](dispatch-agent.md): the per-node Dramatiq consumer that wakes local workers and holds no task authority.
- [Worker Conformance](worker-conformance.md): the suite a worker implementation must pass, and the task contract it follows.
- [Worker Hardware Profile](worker-hardware-profile.md): what a worker measures and proves about its machine, and the media worker image.
- [Remote Render Worker](remote-render-worker.md): proposal for rendering on a separate host: pull assignment and artifact transfer through the Gateway, contract map, failure model, ownership, and acceptance levels (#212).
- [Narration Lifecycle](narration-lifecycle.md): narration is spoken once by a `media.tts` task (Libra), stored as the `audio.narration` artifact, and reused by retries and by revisions that change only the pictures.
- [HTTPS Ingress](ingress.md): Caddy with its internal CA in front of the API and the Gateway, the root certificate, and the remote path.
- [Editorial Integration Boundary](editorial-integration-boundary.md): who owns editorial work and who owns production, both in this repository.
- [Scientific Visual Library](science-library.md): pictures, 3D models, real terrain and scene templates for science videos, their provenance and how a brief finds them.
- [Studio](studio.md): the editorial catalog and queue for Videos with `owner = studio`; requests, presets, credentials, the editorial queue, and the runner protocol (S1, S2; the Claude runner, gates, and UI follow in later shots).
- [Editorial Submission](editorial-submission.md): how an agent outside the engine sends a finished editorial package; routes, documents, limits and error codes.
- [Footage Service Contract](footage-service-contract.md): request and result documents of the footage service (contract only; the service is built in #184).

## Key architecture decisions

- [MVP Storage Model](../decisions/mvp-storage-model.md): NAS for durable shared artifacts, local SSD for worker workspace/scratch, and Google Drive for off-site backup.
- [MVP Job Queue and Task Dispatch](../decisions/mvp-job-queue.md): Dramatiq + Redis for dispatch, with PostgreSQL authoritative for task state and recovery.
- [MVP Worker Runtime](../decisions/mvp-worker-runtime.md): Docker Compose by default; containerized iGPU workers use scoped device passthrough, with native workers reserved for documented exceptions.
- [MVP Worker Scheduling](../decisions/mvp-worker-scheduling.md): Orchestrator selects eligible workers using task requirements and validated worker capabilities.
- [MVP Resource Management](../decisions/mvp-resource-management.md): hard worker concurrency limits combined with dynamic resource-aware admission.
- [MVP Worker Failure and Recovery](../decisions/mvp-worker-failure-recovery.md): bounded automatic retries, checkpoint/resume only when safe, otherwise restart; exhausted or fatal failures enter HOLD for human review.
- [MVP Worker Selection Algorithm](../decisions/mvp-worker-selection-algorithm.md): hybrid scoring ranks eligible workers using resource headroom, current load, data locality, and device suitability after hard eligibility gates.
- [MVP Task Priority and Fairness](../decisions/mvp-task-priority-fairness.md): priority-based ordering of eligible waiting tasks with anti-starvation; no MVP preemption.
- [MVP Task Cancellation](../decisions/mvp-task-cancellation.md): owner-initiated cancel-only control, with durable cancellation requests and cooperative worker termination; no MVP pause/resume.
- [MVP Task Timeout Policy](../decisions/mvp-task-timeout-policy.md): centrally configured execution timeouts per task class, tuned through benchmarks and distinct from queue wait and worker liveness.
- [MVP Task Progress Reporting](../decisions/mvp-task-progress-reporting.md): phase/status reporting by default, trustworthy percentages when available, and independent worker heartbeats.
- [MVP Task Dependency and Workflow](../decisions/mvp-task-dependency-workflow.md): database-first immutable workflow-definition versions in PostgreSQL, canonical JSONB definitions with rebuildable relational node/edge projections, deterministic automatic migration of older supported schema versions without mutating original payloads, automatic atomic publishing and activation as the default version for new instances after all strict graph/contract validations pass; owner-controlled rollback reactivates a previously published immutable version for new instances only; published versions are retained indefinitely in PostgreSQL for MVP; workflow instances are immutable-pinned; rollback eligibility, N-2 schema support, normalized caching, projection recovery, all-of dependencies, workflow cancellation/failure aggregation, single-owner authoring, and conservative graph limits are specified in the workflow lifecycle decision.
- [MVP Workflow Lifecycle and Operations](../decisions/mvp-workflow-lifecycle-and-operations.md): rollback compatibility, indefinite definition retention, schema support/migration, projection recovery, dependency semantics, workflow outcomes, graph limits, and PostgreSQL/migration/audit contracts.

- [Renderer capabilities](renderer-capabilities.md): what each renderer can produce and how a worker advertises it.
