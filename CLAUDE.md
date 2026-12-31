# Agent Instructions — Video Engines

These instructions apply to Claude Code, ChatGPT, and other AI coding agents working in this repository. `AGENTS.md` is a symlink to this file, so there is one source of instructions. Edit `CLAUDE.md`; do not replace `AGENTS.md` with a regular file.

## Mandatory voice policy (2026-12-14)

Use Libra TTS exclusively for all speech synthesis. Never use Piper for any purpose, including tests, previews, benchmarks or fallback. If Libra is unavailable, stop synthesis and report the error. This supersedes earlier examples and instructions.

## Development animation previews

The first Danau Toba render failed at frame zero because the legacy four-cue interpolation ran on a two-sentence shot. Keep that interpolation exclusive to the legacy chase template. For story shots, drive captions and actions with their own sentence timings.

When testing playback, allow more time than the target playback position. A seven-second timeout expired while waiting for the playhead to pass seven seconds in the Phase 5 browser check.

## Git rules for All agents
For all agents:

- Work on a branch and open a pull request. Do not commit or push directly to `main`.
- Claude Code may merge its own pull request once the checks pass and the pull request is mergeable and clean. We decided this on 2026-11-21 for the whole workspace and confirmed it for this repository on 2026-12-08.
- It does not merge pull requests opened by others or by Dependabot, and it does not merge one whose checks failed or are still running.
- Production is installed only from a `v*` tag whose full CI run and release validation are green ([release tag](docs/runbooks/deployment.md#release-tag)); a green pull request does not prove the full suite.

### PREPROD changes do not wait for a pull request (2026-12-17)

A change that only runs in the PREPROD stack — its fixtures, its Compose overlay, worker or
adapter behaviour that PREPROD exercises before production — may be committed on a branch and
deployed to PREPROD without a pull request first. The whole wave of such changes is collected in
**one summary pull request**, so CI runs once instead of once per change: waiting for the full
check suite each time cost more than the review it bought.

The exception stops at production. Anything that reaches `video-engines-prod`, the worker node,
a production image tag, a production Compose overlay or a migration still needs its pull request
with green checks before it is deployed. A PREPROD summary pull request never deploys anything.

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
3. Relevant decision records under `docs/decisions/`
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
Adapted from [andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills) (MIT). These rules favor caution over speed; for trivial changes (typos, obvious one-liners) use judgment.

1. **Think before coding.** Do not assume silently, do not hide confusion, surface trade-offs.
   - State assumptions explicitly. If uncertain, ask.
   - If several interpretations exist, present them instead of picking one silently.
   - If a simpler approach exists, say so. Push back when warranted.
   - If something is unclear, stop, name what is confusing, and ask.
2. **Simplicity first.** The minimum code that solves the problem; nothing speculative.
   - No features beyond the request, no abstractions for single-use code, no flexibility or configuration nobody asked for.
   - No error handling for impossible scenarios.
   - If 200 lines could be 50, rewrite it.
   - Check: would a senior engineer call this overcomplicated? If yes, simplify.
3. **Surgical changes.** Touch only what you must; clean up only your own mess.
   - Do not improve adjacent code, comments, or formatting, and do not refactor what is not broken.
   - Match the existing style, even if you would write it differently.
   - Mention unrelated dead code; do not delete it.
   - Remove imports, variables, and functions that your own change made unused; leave pre-existing dead code unless asked.
   - Check: every changed line traces directly to the request.
4. **Goal-driven execution.** Define success criteria and loop until they are verified.
   - "Add validation" becomes "write tests for invalid inputs, then make them pass"; "fix the bug" becomes "write a test that reproduces it, then make it pass"; "refactor X" becomes "tests pass before and after".
   - For multi-step work, state a short plan first: `1. [step] → verify: [check]`.

These rules sit alongside the core principles and documentation rules below; where a project rule is stricter, the stricter rule wins.

## User-first workflows (mandatory)

- **Do not add administrative steps without a concrete user benefit.** Optimize for the shortest successful path from user intent to finished content, not for internal process formality. Prefer sensible defaults and automatic progression over additional fields, settings, toggles, acknowledgements, confirmations, or approvals.
- **Install means ready to use.** When an owner creates or imports a custom production skill, automatically validate it and enable it when the necessary technical and security checks pass. Default missing optional metadata (including `user-invocable`) appropriately for the selected purpose. Do not require separate manual validation, activation, or metadata editing merely to make a valid skill selectable. Honor an explicit choice to keep a skill internal or disabled.
- **Every new feature is on by default** (we decided this on 2026-12-26). A merged feature works without a flag, an `.env` entry or a settings change; a flag only switches it off (explicit `0`/`false`). This supersedes older "default off" rules.
  - The default is the same in code, Compose, example env files, UI and docs, and Compose forwards every flag the code reads.
  - Do not merge an unfinished feature switched off; finish it first.
  - When a credential or worker is missing, the feature stays on, shows the reason and the fix, and holds up nothing else.
  - Done means proven on and usable on a fresh install without extra configuration, and in PROD after the deploy. Passing tests is not enough.
  - The only exceptions are publishing publicly, deleting data, weakening security, and development-only tools; give the reason in the pull request. Any other exception needs our explicit approval.
- **Do not block valid production for administrative reasons.** Resolve optional metadata and other recoverable conditions automatically, using the same rules across UI, API, Studio, Scheduler, and runner. Never silently substitute the user's explicit choice. Keep only necessary security, authorization, integrity, real capability, and publication safeguards; if one genuinely prevents progress, explain the specific cause and provide the shortest recovery path.
- Before adding any user-facing step or gate, identify its concrete benefit and why it cannot be handled safely and automatically. If there is no clear benefit, remove or omit it. Acceptance must demonstrate an uninterrupted ordinary user journey, not merely passing individual API tests.

## Production workflow guardrails (mandatory)

- **Server is authoritative.** Derive UI validation and effective values from server contracts, configuration, capabilities and current state. Do not duplicate business rules in the UI or hardcode unverified providers, models, codecs, limits, defaults or statuses. Distinguish unknown/loading, fetch failure and actual rejection. Never turn a transient fetch failure into a permanent denial. For example, do not reject a server-reported LIBRA-TTS value because a local example mentions F5-TTS; distinguish provider from model and allow refresh/reset to the effective server value where applicable.
- **Operational parameter contract (RCV-01).** Before coding, define the server-owned key, type, valid default (or explicitly safe unset), required/nullability, accepted values/ranges/pattern, cross-field and capability validation, and owner UI read/write/reset. The same contract must govern UI, scheduler, runner and intake; ship validation and recovery tests with the feature. Operational policy must not be hardcoded as a rejection gate; security, integrity and actual adapter/worker capability limits still apply. Never silently downgrade quality or change the intended publication channel.
- **No silent deny.** Every block must have a verified reason, actionable UI feedback where applicable, diagnostic logs with a stable reason code or correlation ID, and a recovery path (retry, refresh, correction or escalation). Never log secrets. If recovery is unavailable, explain why and how to escalate. Do not introduce a gate without verified necessity or bypass authorization/security checks.
- **Protect working workflows.** Trace affected automatic and manual paths before changing them. Preserve existing contracts, valid artifacts, retry/resume behavior and compatible configurations. Do not regenerate valid artifacts or rerun completed stages unless a relevant dependency changed.
- **Never draw with primitives; use a 3D model file where it fits** (we decided this on 2026-12-26). Every scene of a Studio Video shows a photo, an AI picture or a registered GLB model. Boxes, balls, cylinders, built-in figures, built-in diagrams and procedural templates are never shown; a Clipen drawing that passes its check counts as an illustration.
  - An object that suits 3D and has an approved GLB in the library is shown with it in every scene about it. When the library has none, the system searches the free catalogs with a clear licence, without a click. A model is approved automatically once it passes the licence, file and visual checks.
  - When no catalog has it, the system builds it with the engine that fits (we decided this on 2026-12-27): Sculta for a detailed object, RootCause for a plant, rock or landform, BoneDry for its motion, Hullyeah to fit the triangle budget, Jolteon for still images, Clipen for a `vector` drawing. It is shown only after the same checks, is labelled schematic, and never stands for documentary evidence. A model of plain boxes, balls and cylinders that does not read as the object is refused like any primitive model. People, crowds and particular named places are never generated.
  - Prefer the detailed model of an object. A low-poly GLB is allowed when it is the right object; a primitive one is not.
  - People, crowds, particular real landscapes and evidence that something real happened stay photos or AI pictures.
  - A model that cannot be found or drawn never holds a Video: the scene shows its picture and the reason is recorded.
  - The owner's explicit `cartoon-2d` or `cartoon-2.5d` style shows no models. This holds for the Studio prompts, for skills and for Videos an agent writes by hand.
- **Keep changes surgical.** Fix the root cause using existing mechanisms. No unrelated refactors, speculative gates, new services, abstractions, dependencies or documents. Follow the existing coding discipline and test policy.

- **Actionable UI.** Every operational state requiring user action must expose an authorized, context-specific action in the UI, or a direct link to the responsible interface. Do not leave users with status-only messages or CLI-only instructions for supported dashboard workflows. For Git-owned videos, expose Studio adoption where supported and a link to the editorial source; preserve ownership and require confirmation for transfers. If an action is unavailable, explain why and provide the next viable step. Derive action availability from the server; do not invent capabilities or bypass permissions.
- **Prove recovery.** A Retry/Unblock button is not proof. Verify that resolving the cause clears the block, updates authoritative state and allows the next stage to execute while preserving valid artifacts. Prefer existing UI/API recovery mechanisms over manual database edits, job recreation or service restarts. Report unverified recovery explicitly.

### Before declaring completion

- [ ] Server-derived validation and values verified; no contradictory UI rules or unverified hardcoding.
- [ ] Every affected denial has a reason, diagnostic log and actionable recovery or escalation.
- [ ] Existing automatic/manual success paths, valid rejection, server failure and recovery covered by relevant regression checks; test alternate server configurations where applicable.
- [ ] Every affected actionable state exposes a working authorized UI action or direct next step; recovery is verified through actual state transition and downstream execution.
- [ ] Diff limited to necessary changes; existing contracts and valid artifacts preserved.
- [ ] Report actual test commands/results, blockers and remaining risks. Never claim unverified success.

## Core principles: clustered, scalable, auditable
Every feature must hold all three. A design that cannot needs a decision record before implementation.

- **Clustered.** One control plane coordinates many execution nodes. No feature may assume a single host, a shared local disk, a fixed hostname, or that work returns to the node that started it. Nodes and workers have stable IDs; work moves between them only through the Worker Gateway and provider-neutral artifact references. In the MVP the cluster is homelab nodes running Docker Compose, not Kubernetes (deferred by `IMPLEMENTATION_GUIDE.md` section 10).
- **Scalable.** Capacity grows by adding workers or nodes, not by changing code. Keep processes stateless apart from PostgreSQL and artifact storage. Bound every queue, retry, batch, page, and query. Put limits in configuration and tune them from measurements.
- **Auditable.** Every state change can answer who, what, when, why, and against which version. Write append-only audit events in the same transaction as the change, carry correlation IDs and stable reason codes, and never overwrite history. Logs never contain secrets.

## System boundaries
- This repository is the only source of the runner's skills, prompts, schemas, scripts and presets (we decided this on 2026-12-22; `udienz/video-editorial` is no longer used to build or run anything).
- This repository owns operational software, workflow state, workers, artifact management, QC, and publishing integrations.
- PostgreSQL is the operational source of truth.
- Artifact Storage owns media and file bytes; database records hold metadata and references.
- Git stores source code, schemas, configuration examples, and reviewed technical documentation, not live job state or media outputs.

The Studio module (`ve_api.studio`) is the single editorial catalog for Videos with `owner = studio`. Videos with `owner = git` are a read-only archive of the old Git catalogue. See [Studio module](docs/decisions/mvp-studio-module.md). Studio also keeps the cost ledger (`studio_cost`; limits are managed settings `studio.cost.*`, and a claim skips AI tasks over a limit), the Family's pronunciation lexicon, and the scene pictures; see `docs/architecture/studio.md`.

## Architectural invariants
- Start with a modular monolith and explicit domain boundaries; do not introduce microservices or Kubernetes without an approved need.
- Separate Control Plane responsibilities from Execution Plane worker responsibilities.
- Workers must use the Worker Gateway/contracts; they must not connect directly to PostgreSQL or Redis.
- Use stable IDs and provider-neutral artifact references. Never put absolute host paths in cross-node messages or persistent contracts.
- Model task leases, heartbeat, expiry, generation/fencing, idempotency, retry, and stale-result rejection where distributed execution is involved.
- Treat PostgreSQL as authoritative; queues and events are delivery mechanisms, not the sole source of truth.
- Do not assume local storage and Google Drive are interchangeable. Local storage is the working provider; Drive is suitable for backup/archive workflows. Stage remote inputs to worker-local scratch before processing. Do not render directly to a mounted Google Drive filesystem.
- Human approval is required before publishing. The one exception is an automatic private upload ([Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md)).
- Platform-specific constraints belong to a deliverable/job profile, not global constants.

## Working method
1. Identify the affected domain and expected behavior.
2. Read relevant contracts, code, tests, and architecture notes.
3. For multi-file or architectural changes, present a short plan before implementation.
4. Make the smallest coherent change and preserve public contracts unless a versioned change is intended.
5. Add or update tests for behavior changes. Fix or extend an existing test first; add a new test file or function only for behavior no existing test covers and for mutation checks of safety guards, and say why in the pull request (we decided this on 2026-12-12).
6. Run relevant checks and report exact commands/results. Locally run `make lint typecheck` and only the test files related to your change. Never run the full suite locally except between 01:00 and 05:00 WIB; CI runs the full suite only on a `v*` tag, and a pull request runs the quick checks and the integration test files it changes (we decided this on 2026-12-31), so run the integration tests your change can affect before you open it. More cores are fine for tests: `make test*` uses `PYTEST_WORKERS` pytest-xdist workers (default: cores minus one; CI sets 4; `0` runs serially). Run `make test-integration` (it includes the FFmpeg tests, which CI does not run) before a deploy or when you change code that FFmpeg tests cover: `test_media_transcode.py`, `test_media_qc.py`, `test_end_to_end.py`, `test_media_pipeline.py`.
7. Update docs and examples in the same change, and run `make docs-check` (see Documentation rules).

## Test governance (mandatory, 2026-12-30)

Tests protect behavior and risk, not the number of functions or a coverage target. This section
strengthens the working method and applies to all agents, including coordinators and reviewers.

**Implementer**
- Before coding, identify the affected behavior, regression risks and existing tests by path.
  Extend an existing test/fixture first; use parameterization for equivalent cases and reuse
  domain-specific fixtures instead of copying their setup. A test per function, feature, helper,
  getter or wrapper is not required. Do not add tests just to reach a coverage percentage.
- Add a new test function or file only for an uncovered behavior/risk or a demonstrated safety
  guard mutation. Prefer externally observable results over internal call counts, private names
  or source-text assertions unless the implementation constraint is an explicit safety contract.
- Preserve meaningful regression coverage, especially authorization, integrity, idempotency,
  concurrency, recovery, QC, publication, and complete Studio/Scheduler production journeys.
  Remove, merge or rewrite a test only with evidence that its behavior is obsolete or covered
  elsewhere; name the replacement test or accepted decision. Do not weaken assertions, skip
  failures, change markers or shrink cases merely to make CI pass.
- Do not write tests for tests, test-count checks, fixture setup, or advisory CI reports just to
  satisfy a testing convention. Verify those tools directly with small representative inputs and
  record the result. Only add a regression check where the tool itself controls a meaningful
  independent safety or release risk (for example, incorrect CI job selection could skip required
  checks). Existing meta-tests need a concrete risk or replacement evidence; do not perpetuate
  them automatically.
- Put tests at the cheapest layer that proves the behavior. Pure logic belongs in unit tests;
  real PostgreSQL/Redis/service interactions belong in integration tests. Mark FFmpeg only
  where it is genuinely required (not a mixed module); maintenance markers need a documented
  legacy reason. Never hide ordinary PR coverage behind a maintenance or FFmpeg marker.
- Batch related changes into one coherent commit/PR. Run relevant targeted checks locally;
  do not duplicate the full CI run or benchmark unnecessarily.

**PR evidence and review**
- Every PR affecting behavior or tests includes a concise `Test impact` section: existing tests
  extended/reused; new or removed functions/files and the uncovered risk or replacement evidence;
  marker changes and their reason; exact commands/results and remaining gaps. Use "none" with a
  reason when a category does not apply. No separate report is required.
- Any addition/removal of a test function/file, weakened assertion, or change in test selection
  needs review by a reviewer other than the implementing agent before merge. The reviewer checks
  the actual diff against existing tests, the accepted behavior, CI's advisory report and the
  required evidence. A coordinator may delegate that review to an independent agent. Record
  reviewer identity and explicit PASS or unresolved findings in the PR. Self-merge permission
  above does not waive this review; if independent review is unavailable, obtain owner approval.
- A coordinator must not mark the work done or authorize merge with unexplained test growth,
  obsolete assumptions, lost coverage, unresolved review findings or unverified results. A green
  CI is necessary, not sufficient. Resolve legitimate findings rather than manipulating counts.

**CI oversight**
- The existing CI change-classification job reports Python test files/functions added or removed,
  possible structurally identical tests, and module-level FFmpeg/maintenance markers in changed
  modules. Review these signals, and explain any legitimate growth or exceptions in the PR.
  These are advisory signals, not proof of semantic duplication; there is no numeric test-count
  cap or automatic deletion. This report does not replace existing required checks or review.
  If the report is unavailable, the reviewer checks the diff manually and records the limitation.

## Documentation rules
1. A feature, contract, configuration variable, or operational change is not done until its documentation ships in the same pull request: folder README, `docs/`, decision record, or runbook, whichever applies.
2. Documentation must match the code at every merge. When behavior changes, find every document that describes it and update it.
3. No orphan documents. Every Markdown file must be reachable by links starting from `README.md`, `CLAUDE.md`, or `AGENTS.md`. Link a new document from its folder README or from `docs/README.md`.
4. Outdated documents move to `docs/archive/` instead of being deleted: `git mv` the file, add a note at the top (date, reason, replacement), and list it in `docs/archive/README.md`. Active documents link only to `docs/archive/README.md`, never to an archived file.
5. Do not read `docs/archive/` for current guidance, decisions, or status. Open it only when the user explicitly asks about history.
6. `make docs-check` (`scripts/check_docs.py`) checks links, anchors, orphans, and archive links. It runs in CI and must pass.

## Platform adapters: agree the fields first
Before writing any platform adapter (YouTube, Instagram, TikTok, and later ones), list every field the platform accepts, say for each whether we send it and where its value comes from, and get the owner's answer in AskUserQuestion. Do this before the code, not after. Choosing a "minimal" set alone and building it forces a second round of work (the YouTube adapter in #134 sent only the title, privacy, and category, and the owner had to ask for the rest). Record the agreed table in `docs/architecture/publishing-adapters.md`; a field not in that table is not sent. Include scheduling, language, tags, license, audience declarations, and thumbnails in the list even when they look optional.

## Work tracking
- The roadmap is the GitHub milestones M0-M9 (https://github.com/udienz/video-engines/milestones). Tasks are issues in a milestone with an `area:*` label. Open owner decisions are issues labelled `decision-needed`.
- A pull request names the issues it closes (`Closes #n`). Open an issue for new work before starting it.
- `docs/implementation-roadmap.md` holds milestone status and the evidence. Close a milestone only after its exit criteria and evidence are recorded there.

## Change safety
- Do not delete, rename, migrate production data, rotate credentials, or change deployment/network exposure without explicit approval.
- Never commit secrets, tokens, private keys, personal data, or real environment files.
- Do not invent successful test, deployment, backup, or restore outcomes.
- Avoid introducing paid services or dependencies without explaining the trade-off and obtaining approval.
- Keep hardware-specific tuning configurable; do not assume GPU acceleration is available.
- Do not silently change shared contracts without considering runner and worker compatibility.
- Do not delete data, run destructive migrations, expose new network services, or deploy changes without explicit approval.
- Do not mark a task, backup, restore, deployment, or test successful unless verified.
- Keep proposals distinct from accepted decisions.

- Check the destination's `auto_private` setting before sending test packages. Production intake uploaded test renders to YouTube privately after QC because the sender's handoff text did not control distribution. For a render-only test, use isolated workers without a publishing destination.
- For the Studio preview, mount the workflow and fixture files individually. A nested workflow mount failed on a fresh read-only fixture directory because Docker could not create its mount point. Check with a newly generated fixture.
- For narrated animation, round shared sentence boundaries once. Rounding the start and duration separately produced one-frame overlaps in the story timeline. Test adjacent fractional durations.

## Technology choices
Previously discussed candidates include React/Vite/TypeScript, FastAPI, PostgreSQL, Redis, n8n, and Docker Compose. Treat any technology not yet recorded as an accepted decision in `docs/decisions/` as a proposal, not an immutable requirement.

## Output expectations
Use Indonesian by default when the user communicates in Indonesian. Summarize changed paths, architectural impact, tests run, operational risks, and remaining decisions. Keep source identifiers, API fields, schema keys, and filenames stable and machine-readable.

When writing codes write in English do not write in Indonesian include comments.
