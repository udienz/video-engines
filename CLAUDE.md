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

## Core principles: clustered, scalable, auditable
Every feature must hold all three. A design that cannot needs a decision record before implementation.

- **Clustered.** One control plane coordinates many execution nodes. No feature may assume a single host, a shared local disk, a fixed hostname, or that work returns to the node that started it. Nodes and workers have stable IDs; work moves between them only through the Worker Gateway and provider-neutral artifact references. In the MVP the cluster is homelab nodes running Docker Compose, not Kubernetes (deferred by `IMPLEMENTATION_GUIDE.md` section 10).
- **Scalable.** Capacity grows by adding workers or nodes, not by changing code. Keep processes stateless apart from PostgreSQL and artifact storage. Bound every queue, retry, batch, page, and query. Put limits in configuration and tune them from measurements.
- **Auditable.** Every state change can answer who, what, when, why, and against which version. Write append-only audit events in the same transaction as the change, carry correlation IDs and stable reason codes, and never overwrite history. Logs never contain secrets.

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
- Human approval is required before publishing. The one exception is an automatic private upload ([Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md)).
- Platform-specific constraints belong to a deliverable/job profile, not global constants.

## Working method
1. Identify the affected domain and expected behavior.
2. Read relevant contracts, code, tests, and architecture notes.
3. For multi-file or architectural changes, present a short plan before implementation.
4. Make the smallest coherent change and preserve public contracts unless a versioned change is intended.
5. Add or update tests for behavior changes.
6. Run relevant checks and report exact commands/results. Before opening a pull request, run `make test-integration` locally once: it includes the FFmpeg tests, which CI does not run.
7. Update docs and examples in the same change, and run `make docs-check` (see Documentation rules).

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
- Do not silently change shared contracts without considering Video Editorial and worker compatibility.

## Technology choices
Previously discussed candidates include React/Vite/TypeScript, FastAPI, PostgreSQL, Redis, n8n, and Docker Compose. Treat any technology not yet recorded as an accepted decision in `docs/decisions/` as a proposal, not an immutable requirement.

## Output expectations
Use Indonesian by default when the user communicates in Indonesian. Summarize changed paths, architectural impact, tests run, operational risks, and remaining decisions.
