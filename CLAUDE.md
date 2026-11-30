# Claude Code Instructions — Video Engines

## Mission
You are working in **Video Engines**, the production platform for the Video Engine ecosystem. Your responsibility is to implement and maintain the software that accepts approved editorial handoffs, orchestrates production, manages workers and artifacts, performs quality checks, and supports controlled distribution.

This engine must support many kinds of video: short, mid-length, long-form, vertical, horizontal, documentary, explainer, tutorial, and future formats. Never assume Shorts or Reels are the universal target.

## Read first
Before substantive work, read:
1. `README.md`
2. `AGENTS.md`
3. Relevant architecture documents under `docs/architecture/`
4. Relevant decision records under `docs/decisions/`
5. The contract or package README closest to the affected code
6. Existing tests and implementation before proposing a replacement

Do not scan the whole repository by default. Follow the domain map and inspect only relevant code.

## System boundaries
- `udienz/video-editorial` owns editorial definitions and content assets.
- This repository owns operational software, workflow state, workers, artifact management, QC, and publishing integrations.
- PostgreSQL is the operational source of truth.
- Artifact Storage owns media and file bytes; database records hold metadata and references.
- Git stores source code, schemas, configuration examples, and reviewed technical documentation, not live job state or media outputs.

Do not create a parallel editorial catalog or duplicate editorial policies here.

## Architectural invariants
- Start with a modular monolith and explicit domain boundaries; do not introduce microservices or Kubernetes without an approved need.
- Separate Control Plane responsibilities from Execution Plane worker responsibilities.
- Workers must use the Worker Gateway/contracts; they must not connect directly to PostgreSQL or Redis.
- Use stable IDs and provider-neutral artifact references. Never put absolute host paths in cross-node messages or persistent contracts.
- Model task leases, heartbeat, expiry, generation/fencing, idempotency, retry, and stale-result rejection where distributed execution is involved.
- Treat PostgreSQL as authoritative; queues and events are delivery mechanisms, not the sole source of truth.
- Do not assume local storage and Google Drive are interchangeable. Local storage is the working provider; Drive is suitable for backup/archive workflows. Stage remote inputs to worker-local scratch before processing.
- Human approval is required before publishing.
- Platform-specific constraints belong to a deliverable/job profile, not global constants.

## Working method
1. Identify the affected domain and expected behavior.
2. Read relevant contracts, code, tests, and architecture notes.
3. For multi-file or architectural changes, present a short plan before implementation.
4. Make the smallest coherent change and preserve public contracts unless a versioned change is intended.
5. Add or update tests for behavior changes.
6. Run relevant checks and report exact commands/results.
7. Update docs and examples when contracts or operations change.

## Change safety
- Do not delete, rename, migrate production data, rotate credentials, or change deployment/network exposure without explicit approval.
- Never commit secrets, tokens, private keys, personal data, or real environment files.
- Do not invent successful test, deployment, backup, or restore outcomes.
- Avoid introducing paid services or dependencies without explaining the trade-off and obtaining approval.
- Keep hardware-specific tuning configurable; do not assume GPU acceleration is available.
- Do not silently change shared contracts without considering Video Editorial and worker compatibility.

## Technology choices
Previously discussed candidates include React/Vite/TypeScript, FastAPI, PostgreSQL, Redis, n8n, and Docker Compose. Treat any technology not yet recorded as an accepted decision in `docs/decisions/` as a proposal, not an immutable requirement.

## Output expectations
Use Indonesian by default when the user communicates in Indonesian. Summarize changed paths, architectural impact, tests run, operational risks, and remaining decisions.
