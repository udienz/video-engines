# MVP Task Progress Reporting

- Status: Accepted
- Decision date: 2026-11-30
- Scope: Progress, liveness, and status reporting for production tasks

## Decision

Use **hybrid progress reporting**: phase-based progress is the baseline; report a percentage only when the execution adapter can provide a meaningful and sufficiently reliable estimate. Workers also send heartbeats and human-readable/structured status updates.

A percentage is optional telemetry, not a promise of exact completion time. The dashboard must not invent or extrapolate a precise percentage when the underlying engine cannot support it.

## Reporting contract

- Every task reports its lifecycle state and current phase using a stable, documented phase vocabulary appropriate to its task class.
- At minimum, distinguish queue/waiting, input staging, initialization, active execution, output finalization/promotion, and terminal outcome where those phases apply.
- Task-specific phases may add detail, such as rendering, TTS generation, encoding/transcoding, or QC, without changing the authoritative lifecycle state.
- A worker may report percentage progress only when the adapter provides a meaningful denominator or reliable progress signal. Otherwise omit percentage and show the current phase/status.
- Progress may be monotonic within a phase where the adapter supports that guarantee. Phase transitions may reset phase-local progress; the UI must distinguish phase progress from overall task progress.
- Do not synthesize a whole-task percentage by averaging phases unless phase weights are explicitly measured and validated.
- Workers report structured status messages and relevant progress metadata through the Worker Gateway/API. Avoid high-frequency noisy logs as a substitute for progress events.
- Heartbeats are separate from progress. A task can be alive without measurable progress, and progress updates do not replace heartbeat/lease renewal.
- The Orchestrator remains authoritative for task lifecycle state, timeout, cancellation, lease, and recovery transitions.

## Dashboard behavior

- Always show the authoritative task state and current phase/status when known.
- Show a percentage/progress bar only when a trustworthy percentage is available; otherwise show phase and status text without a misleading empty or guessed bar.
- Show last heartbeat/update time and indicate stale reporting when the worker misses the configured liveness window.
- Distinguish execution progress from queue wait, staging, finalization, retry backoff, cancellation requested, and terminal state.
- Do not infer that a task is hung solely because percentage has not changed when heartbeats remain healthy; expose lack of progress as a diagnostic signal where useful.
- Show timeout/cancellation/recovery state using the Orchestrator's authoritative state, not worker-supplied display text.

## Storage and event handling

- PostgreSQL stores current task phase/status, latest trustworthy progress snapshot, timestamps, and authoritative lifecycle state.
- Progress event history may be retained at a bounded rate or summarized; do not store every noisy update indefinitely.
- Redis/Dramatiq remains dispatch infrastructure, not the source of truth for progress or task state.
- Worker updates must be authenticated, associated with the active task attempt/generation, and rejected when they arrive from a stale or cancelled generation.
- Keep status/phase identifiers versioned or backward-compatible so worker adapters can evolve without breaking the dashboard.

## Initial adapter expectations

- FFmpeg may expose numeric progress when the selected operation/build provides a reliable machine-readable signal.
- Remotion/rendering may report lifecycle phases and only report numeric progress when the render adapter can derive a credible value.
- TTS adapters may report preparation/generation/finalization phases; percentage is optional and depends on the backend's actual progress interface.
- Adapter-specific support must be validated rather than inferred from the tool name alone.

## Consequences

### Benefits

- Dashboard remains useful across engines with different progress-reporting capabilities.
- Avoids false precision and misleading percentages.
- Heartbeats, phase changes, and progress are independently useful for diagnosing stalled or slow work.

### Trade-offs

- UI presentation varies by adapter capability.
- A stable phase vocabulary and update-rate policy are needed.
- Some tasks will show phase/status only, without a percentage.

## Deferred

- Exact phase vocabulary and task-class phase maps.
- Heartbeat interval, progress update frequency, stale thresholds, and event retention limits.
- Whether phase-local or overall percentages are supported for each adapter.
- Progress event schema/version and API transport details.
- ETA estimation and historical runtime prediction.
