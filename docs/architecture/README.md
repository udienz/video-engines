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

- [Renderer capabilities](renderer-capabilities.md): what each renderer can produce and how a worker advertises it.
