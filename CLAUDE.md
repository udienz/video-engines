# Agent Instructions — Video Engines

These instructions apply to Claude Code, ChatGPT, and other AI coding agents working in this repository. `AGENTS.md` is a symlink to this file, so there is one source of instructions. Edit `CLAUDE.md`; do not replace `AGENTS.md` with a regular file.

## Mandatory voice policy (2026-12-14)

Use Libra TTS exclusively for all speech synthesis. Never use Piper for any purpose, including tests, previews, benchmarks or fallback. If Libra is unavailable, stop synthesis and report the error. This supersedes earlier examples and instructions.

## Development animation previews

Animation and playback test notes (apply when you touch story shots or playback checks). Full text: [engineering rules](docs/agents/engineering-rules.md#development-animation-previews).

## Git rules for All agents
For all agents:

- Work on a branch and open a pull request. Do not commit or push directly to `main`.
- Claude Code may merge its own pull request once the checks pass and the pull request is mergeable and clean. We decided this on 2026-11-21 for the whole workspace and confirmed it for this repository on 2026-12-08.
- It does not merge pull requests opened by others or by Dependabot, and it does not merge one whose checks failed or are still running.
- Production is installed only from a `v*` tag whose full CI run and release validation are green ([release tag](docs/runbooks/deployment.md#release-tag)); a green pull request does not prove the full suite.

### PREPROD changes do not wait for a pull request (2026-12-17)

PREPROD-only changes may be deployed to PREPROD before their pull request, collected in one summary PR; anything that reaches production still needs its green PR. Full text: [engineering rules](docs/agents/engineering-rules.md#preprod-changes-do-not-wait-for-a-pull-request-2026-12-17).

## Mission
You are working in **Video Engines**, the production platform for the Video Engine ecosystem. Your responsibility is to implement and maintain the software that accepts approved editorial handoffs, orchestrates production, manages workers and artifacts, performs quality checks, and supports controlled distribution.

This engine must support many kinds of video: short, mid-length, long-form, vertical, horizontal, documentary, explainer, tutorial, and future formats. Never assume Shorts or Reels are the universal target. Duration, aspect ratio, resolution, codecs, and platform destination stay configurable per deliverable/job.

It owns dashboard/API, orchestration, operational records, node and worker management, media processing, artifact storage, QC, publishing workflows, deployment, and operations.

## Read first
To install, operate or repair an installation instead of changing code, read [the guide for agents](docs/agents/README.md) and skip the list below.

At the start of a new or resumed session, if `HANDOVER.md` exists, read it first and continue its highest-priority unfinished task before taking unrelated work. A quota interruption does not reset task priority or justify repeating completed reconnaissance.

Before substantive work, read:
1. `README.md`
2. Relevant architecture documents under `docs/architecture/`
3. Relevant decision records. They live in the owner's private workspace, see [decision records](docs/decisions/README.md)
4. The contract or package README closest to the affected code
5. Existing tests and implementation before proposing a replacement
6. Before creating or changing any frontend UI, read and follow [UI-DESIGN-RULES.md](UI-DESIGN-RULES.md):
   reuse the existing patterns and shared components, check the result in a browser, and state the
   gaps. Passing code tests alone does not show that a UI change is done.
7. For whatever reason never use piper TTS, use LIBRA TTS for anything.

When resuming work in a worktree, verify its actual path with `git worktree list` and run commands from that path. If `rg` is unavailable, use `grep` or `find`; do not stop before trying an available tool.

Do not scan the whole repository by default. Follow the domain map and inspect only relevant code.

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

## Coding discipline (always apply)

Think before coding, keep it simple, change only what the request needs, verify until proven. Full text: [engineering rules](docs/agents/engineering-rules.md#coding-discipline-always-apply).

## User-first workflows (mandatory)

No administrative step without a user benefit; install means ready; every new feature is on by default; never block valid production for paperwork. Full text: [engineering rules](docs/agents/engineering-rules.md#user-first-workflows-mandatory).

## Production workflow guardrails (mandatory)

The server is authoritative, one parameter contract (RCV-01) before coding, no silent deny, protect working workflows, no primitive shapes in video, actionable UI, prove recovery, and the completion checklist. Full text: [engineering rules](docs/agents/engineering-rules.md#production-workflow-guardrails-mandatory).

## Custom visual style enforcement (mandatory)

Never ship an unstyled visual output or rely on a third-party engine, application, library, browser, model or renderer's implicit visual defaults. Every new or changed visual integration must resolve an explicit, project-owned or owner-selected style automatically, including its fallback. Inspect representative rendered output before declaring completion. Preserve existing frozen bundles and do not add production approval gates. Full text: [engineering rules](docs/agents/engineering-rules.md#custom-visual-style-enforcement-mandatory).

## Core principles: clustered, scalable, auditable
Every feature must hold all three. A design that cannot needs a decision record before implementation.

- **Clustered.** One control plane coordinates many execution nodes. No feature may assume a single host, a shared local disk, a fixed hostname, or that work returns to the node that started it. Nodes and workers have stable IDs; work moves between them only through the Worker Gateway and provider-neutral artifact references. In the MVP the cluster is homelab nodes running Docker Compose, not Kubernetes (deferred by `IMPLEMENTATION_GUIDE.md` section 10).
- **Scalable.** Capacity grows by adding workers or nodes, not by changing code. Keep processes stateless apart from PostgreSQL and artifact storage. Bound every queue, retry, batch, page, and query. Put limits in configuration and tune them from measurements.
- **Auditable.** Every state change can answer who, what, when, why, and against which version. Write append-only audit events in the same transaction as the change, carry correlation IDs and stable reason codes, and never overwrite history. Logs never contain secrets.

## System boundaries
- This repository is the only source of the runner's skills, prompts, schemas, scripts and presets (we decided this on 2026-12-22).
- This repository owns operational software, workflow state, workers, artifact management, QC, and publishing integrations.
- PostgreSQL is the operational source of truth.
- Artifact Storage owns media and file bytes; database records hold metadata and references.
- Git stores source code, schemas, configuration examples, and reviewed technical documentation, not live job state or media outputs.

The Studio module (`ve_api.studio`) is the single editorial catalog for Videos with `owner = studio`. Videos with `owner = git` are a read-only archive of the old Git catalogue. Studio also keeps the cost ledger (`studio_cost`; limits are managed settings `studio.cost.*`, and a claim skips AI tasks over a limit), the Family's pronunciation lexicon, and the scene pictures; see `docs/architecture/studio.md`.

## Architectural invariants
- Start with a modular monolith and explicit domain boundaries; do not introduce microservices or Kubernetes without an approved need.
- Separate Control Plane responsibilities from Execution Plane worker responsibilities.
- Workers must use the Worker Gateway/contracts; they must not connect directly to PostgreSQL or Redis.
- Use stable IDs and provider-neutral artifact references. Never put absolute host paths in cross-node messages or persistent contracts.
- Model task leases, heartbeat, expiry, generation/fencing, idempotency, retry, and stale-result rejection where distributed execution is involved.
- Treat PostgreSQL as authoritative; queues and events are delivery mechanisms, not the sole source of truth.
- Do not assume local storage and Google Drive are interchangeable. Local storage is the working provider; Drive is suitable for backup/archive workflows. Stage remote inputs to worker-local scratch before processing. Do not render directly to a mounted Google Drive filesystem.
- Human approval is required before publishing. The one exception is an automatic private upload.
- Platform-specific constraints belong to a deliverable/job profile, not global constants.

## Working method

Plan, smallest coherent change, tests (extend before adding), which test commands to run and when the full suite may run, docs in the same change. Full text: [engineering rules](docs/agents/engineering-rules.md#working-method).

## Test governance (mandatory, 2026-12-30)

Tests protect behavior and risk: extend existing tests first, add a test only for an uncovered risk, a `Test impact` section and independent review for test additions or removals. Full text: [engineering rules](docs/agents/engineering-rules.md#test-governance-mandatory-2026-12-30).

## Documentation rules

Docs ship with the change, no orphan documents, archive instead of delete, `make docs-check`. Full text: [engineering rules](docs/agents/engineering-rules.md#documentation-rules).

## Platform adapters: agree the fields first

Agree every platform field with the owner before writing an adapter. Full text: [engineering rules](docs/agents/engineering-rules.md#platform-adapters-agree-the-fields-first).

## Work tracking
- The roadmap is the GitHub milestones M0-M9 (https://github.com/udienz/video-engines/milestones). Tasks are issues in a milestone with an `area:*` label. Open owner decisions are issues labelled `decision-needed`.
- A pull request names the issues it closes (`Closes #n`). Open an issue for new work before starting it.
- The implementation roadmap in the owner's private workspace holds milestone status and the evidence. Close a milestone only after its exit criteria and evidence are recorded there.

## Change safety

No destructive or outward-facing change without approval, no secrets, no invented results. Full text: [engineering rules](docs/agents/engineering-rules.md#change-safety).

## Technology choices
Previously discussed candidates include React/Vite/TypeScript, FastAPI, PostgreSQL, Redis, n8n, and Docker Compose. Treat any technology not yet recorded as an accepted decision in `docs/decisions/` as a proposal, not an immutable requirement.

## Output expectations
Use Indonesian by default when the user communicates in Indonesian. Summarize changed paths, architectural impact, tests run, operational risks, and remaining decisions. Keep source identifiers, API fields, schema keys, and filenames stable and machine-readable.

When writing codes write in English do not write in Indonesian include comments.
