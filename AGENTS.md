# Agent Instructions — Video Engines

These instructions apply to ChatGPT and other AI coding agents working in this repository. Claude Code also has repository-specific guidance in `CLAUDE.md`; read both when using Claude Code.

## Start here
1. Read `README.md`.
2. Read the relevant architecture and decision documents under `docs/`.
3. Read the closest folder-level README and applicable contract definitions.
4. Inspect existing implementation and tests before editing.

## Repository purpose
Video Engines is the operational production platform. It supports video of any duration, aspect ratio, narrative form, production method, and distribution platform. It is not a Shorts-only application.

It owns dashboard/API, orchestration, operational records, node and worker management, media processing, artifact storage, QC, publishing workflows, deployment, and operations.

Editorial source material belongs in `udienz/video-editorial`.

## Navigation map
- `apps/`: frontends and user-facing applications
- `services/api/`: external/internal application API
- `services/orchestrator/`: workflow and job coordination
- `services/node-manager/`: node inventory, health, and capability registration
- `services/worker-gateway/`: authenticated worker communication boundary
- `workers/`: execution components grouped by responsibility
- `packages/contracts/`: versioned API, event, task, and artifact contracts
- `packages/artifact-storage/`: provider-neutral artifact manager and adapters
- `packages/shared/`: shared utilities that have a clear cross-domain need
- `infrastructure/`: deployment, networking, monitoring, and backup
- `config/`: non-secret configuration examples and schemas
- `docs/`: architecture, decisions, workflows, and runbooks
- `tests/`: unit, integration, and end-to-end tests
- `scripts/`: repeatable developer/maintenance commands

## Non-negotiable architecture rules
- PostgreSQL owns operational state; Redis/queues do not become the source of truth.
- Workers communicate through documented gateway/contracts and never access the database or queue directly.
- Use provider-neutral artifact IDs and object keys; never persist machine-specific absolute paths in shared contracts.
- Separate working storage from backup/archive providers. Do not render directly to a mounted Google Drive filesystem.
- Design execution for retries, idempotency, task lease expiry, heartbeats, fencing/generation, and stale-result rejection.
- Keep human approval before publication, except for an automatic private upload ([Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md)).
- Keep duration, aspect ratio, resolution, codecs, and platform destination configurable per deliverable/job.
- Keep secrets out of Git and logs.

## Change workflow
1. Clarify the requested behavior and affected domain.
2. Trace relevant API/schema/worker interactions before changing a contract.
3. For broad changes, establish a concise plan and identify compatibility impact.
4. Implement the smallest complete change.
5. Add/update tests and run relevant checks.
6. Update API/contract docs, examples, and runbooks where needed.
7. Report files changed, checks run, outcomes, risks, and unresolved decisions.

## Safety and scope
- Do not delete data, run destructive migrations, expose new network services, or deploy changes without explicit approval.
- Do not assume a hardware accelerator or paid third-party service is available.
- Do not duplicate editorial content or silently edit the Video Editorial repository as a side effect.
- Do not mark a task, backup, restore, deployment, or test successful unless verified.
- Keep proposals distinct from accepted decisions.

## Principles, documentation, and tracking
The coding discipline (think before coding, simplicity first, surgical changes, goal-driven execution), the core principles (clustered, scalable, auditable), the documentation rules (docs ship with the feature, no orphan documents, outdated documents go to `docs/archive/`, `make docs-check` must pass), and the work-tracking rules (GitHub milestones and issues) in [CLAUDE.md](CLAUDE.md) apply to every agent. Do not use `docs/archive/` as current guidance.

## Language
Use the user's language, usually Indonesian, for explanations. Keep source identifiers, API fields, schema keys, and filenames stable and machine-readable.
