# Studio Calendar and Roadmap Implementation Plan

> **For agentic workers:** Execute this plan in this session, sequentially. Do not spawn subagents.

**Goal:** Complete I03 calendar acceptance, then implement eligible I04, Wave J, and Wave K scope without duplicating existing systems or deploying production.

**Architecture:** Extend the existing read-only Studio calendar projection over schedules, requests, canonical Studio video state, and publication records. Then reconcile each subsequent wave against current code, issues, and release governance; reuse existing records and runtime integration points.

**Tech Stack:** Python, FastAPI, SQLAlchemy, PostgreSQL, React, TypeScript, Vitest, pytest.

**Spec:** Approved I03 design in conversation; roadmap `project/video-engines/brainstorming/CONSOLIDATED-ROADMAP.md` sections 6.4–8.

## Global Constraints

- One agent only; no subagents.
- Calendar remains read-only and bounded; future planned occurrences come only from active schedules.
- Manual requests appear at actual `created_at`, labeled Manual / Actual; no planning table or required planned-date field.
- Publication events use actual publication timestamps; current production status comes from the canonical active revision.
- Preserve existing schedule identity, timezone, shadow provenance, archive history, and valid variants.
- No production deployment without explicit authorization; no changes outside the approved repository scope.
- Reuse existing taxonomy, deduplication, runtime, and configuration mechanisms; no second inventory or speculative framework.

## Review Focus

- DST and local-slot identity must not duplicate a scheduled occurrence; preserve the existing scheduler key.
- Manual requests must be actual-only and dated by `created_at`, never represented as future planned occurrences.
- Superseded revisions must not replace canonical active-revision status.
- Planned publication time and actual publication time must remain distinct; only actual publication events populate actual timestamps.
- Invalid/unknown filters and large ranges must retain server-side bounds and actionable API behavior.

---

### Task 1: Complete I03 calendar projection and API

**Files:** `services/api/src/ve_api/studio/calendar_view.py`, `services/api/src/ve_api/studio/owner.py`, relevant API contracts and tests, `tests/integration/test_studio_calendar.py`, architecture docs.

**Interfaces:** Extend the existing `build_calendar`/`StudioCalendarView` projection and owner-only `GET /v1/owner/studio/calendar`. No new table or required request field. Add bounded month/week/agenda range and server-backed filters for schedule/category/language/format/status/profile. Include independent requests at `created_at` as Manual / Actual. Include linked request/video details from canonical active revision and actual publication event timestamps.

- [x] Inspect relevant contracts, inventory and publication query helpers and tests. Current projection is in `calendar_view.py`; canonical inventory and publication event helpers are in `inventory_videos.py`, `operations.py`, and `inventory_query.py`. No calendar range/filter inputs exist yet.
- [x] Extend existing calendar integration tests for request-only manual actuals, filters/ranges, and rejected invalid ranges. Active revision/publication timestamp tests remain unimplemented.
- [x] Implement bounded range and filter parameters, request-only manual actuals, and publication records using existing rows.
- [x] Run focused API tests (`54 passed` across calendar/schedule/request), lint/typecheck, and update architecture documentation.

### Task 2: Complete I03 dashboard views and acceptance

**Files:** `apps/dashboard/src/ui/views/StudioCalendar.tsx`, calendar tests, i18n, generated API schema, dashboard navigation/headings if needed.

**Interfaces:** Consume the bounded calendar response from Task 1. Provide month, week, and mobile agenda presentations, period navigation and Today, with supported filters. Keep navigation read-only and keep manual actuals visually distinct from scheduled occurrences.

- [x] Extend dashboard tests for filter options and manual-run labels; period navigation, publication, and responsive agenda browser behavior remain unverified.
- [x] Implement month/week/agenda date windows, period navigation, today, filters, actual request/publication tables, and localization.
- [x] Regenerate API schema and pass dashboard tests (178), i18n, typecheck, lint (four existing warnings), and build (existing chunk-size warning).
- [ ] Run browser acceptance once for EN/ID desktop/mobile. Harness fixture and browser smoke remain outstanding; no browser acceptance claim.
- [x] Docs check passed. PR evidence, CI, issue linkage, and release handoff remain outstanding. Do not deploy.

### Task 3: Reconcile and implement I04 Editorial Memory

**Files:** Existing Studio taxonomy/deduplication contracts and implementation, relevant tests/docs; create or update the GitHub issue before implementation if no matching issue exists.

**Approved design (2026-12-21):** Advisory editorial memory, not a scheduler, duplicate-check, or lifecycle redesign. Global title checks and request idempotency remain unchanged. Related topics with distinct titles/angles may proceed. Use supported series/episode/translation/revision flows; no `follow_up` field or new workflow. Technical failures never imply editorial rejection. No inference calls, vector store, service, duplicate inventory, or mandatory administration.

**Interfaces:** `editorial_memory.snapshot(conn, schedule_key, preset_key, language, video_format, category) -> dict[str, Any]`, attached as `input.editorial_memory` when queuing discovery. Existing task materialization transports the same snapshot to `.studio/task.json`; the discovery prompt consumes it. Read existing Studio Topic/Family/Video/request and append-only owner audit events. No migration or owner-writable setting is needed.

**Output contract:** version 1, advisory true; arrays `videos` (40), `pending_requests` (20), `decisions` (20), empty on fresh install. Match preset brand and base language/format; prioritize the originating schedule and matching category, then recency with stable ID ties. Field excerpts are bounded (titles/context/taxonomy/reasons 512 characters, identifiers 200). These are transport safety caps, not production rejection policy. Decisions include explicit user script-review/pre-handoff approvals, rejections and changes, never task failure/cancellation or inferred topic blacklists. Snapshot is historical advisory context; live duplicate checks remain authoritative. Missing old-task snapshots are accepted by the prompt.

**Files:** new focused `services/api/src/ve_api/studio/editorial_memory.py`; existing `schedule.py`, `runner/prompts/studio-discover.md`, runner provenance, schedule integration tests, Studio architecture and implementation roadmap.

- [x] Reconcile #544 merged at `55a8062`, #546 open, clean I04 branch; existing audit records already preserve owner decisions and reasons.
- [x] Define output contract above; no new operational parameters.
- [x] Extend schedule tests for empty/materialized memory, relevance and bounds, explicit owner rejection versus technical states, concurrent cross-schedule duplicate title and distinct related angle. Keep manual/translation/revision tests.
- [x] Implement snapshot and prompt consumer; retain all existing title-check code unchanged.
- [x] Run affected integration tests, lint/typecheck and runner provenance checks; run isolated PREPROD API acceptance with synthetic data and no production credentials or publication.
- [ ] Open #546 PR, require green CI and CLEAN merge state, merge, and record exact candidate/release readiness. No PROD deployment.

### Task 4: Reconcile and implement eligible Wave J

**Files:** Existing AI runtime settings, skill portability and pipeline acceptance code/docs/tests; create or update GitHub issue(s) before implementation if needed.

- [ ] Reconcile OmniRoute runtime configuration and supported settings with current server contracts and deployment evidence.
- [ ] Validate representative skill portability without introducing a routing layer.
- [ ] Prove manual and scheduled pipeline acceptance using available isolated development fixtures; preserve rollback and do not cut over production.
- [ ] Run targeted tests/docs checks and record what is implementation-verified versus host-validated.

### Task 5: Reconcile and implement eligible Wave K

**Files:** Existing observability and selective-scene regeneration code/docs/tests; create or update GitHub issue(s) before implementation if needed.

- [ ] Reconcile K01/K02 against current code and issues; defer visual intelligence and other unproven scope.
- [ ] Implement only gaps established by evidence, preserving valid artifacts and existing retry/fencing semantics.
- [ ] Run targeted tests/docs checks and record remaining host/production acceptance separately.

### Task 6: Combined release readiness and checkpoint

- [ ] Assemble I03+I04 release-candidate evidence and required CI links without merging/deploying outside governance.
- [ ] Record Wave J/K status, blockers, branch/PR references, exact validation commands and next action in the task checkpoint and handoff.
- [ ] Release the coordination lock only after progress is persisted.
