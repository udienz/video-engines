# MVP Execution Defaults

- Status: Accepted as starting defaults (not confirmed by measurement)
- Decision date: 2026-12-01
- Scope: Numeric values that earlier decisions left open
- Issues: decided in #57; implemented through #32

## Decision

We accepted these values as starting defaults. Every one is configuration, none is hard-coded. In Milestone 8 an automated benchmark run replaces them with measurements, and this record then gets a superseding entry.

| Setting | Default | Notes |
|---|---|---|
| Heartbeat interval | 15 s | |
| Lease duration | 60 s, renewed on each heartbeat | Four missed heartbeats before expiry |
| Expiry grace before fencing | 15 s | The old generation is fenced after 75 s of silence |
| Automatic attempts per task | 3 (first run and 2 retries) | Transient failures only; fatal and unsafe unknown failures go to HOLD |
| Retry backoff | 30 s, doubling, 25% jitter, capped at 10 min | |
| Priority levels | LOW 10, NORMAL 50, HIGH 90 | Integers |
| Aging | +1 effective priority per minute of eligible waiting, capped at +30 | Dependency waiting and backoff do not count |
| Equal effective priority | Oldest `ready_at` first | |
| Hard concurrency per worker | 1 | Raised per worker in configuration |
| Telemetry report interval, stale after | 30 s, 90 s | Stale telemetry makes a worker ineligible for resource-sensitive work |
| Cancel grace before force stop | 30 s | Processes owned by the task only |
| Timeouts (placeholders) | echo 60 s, TTS 15 min, FFmpeg 30 min, Remotion 60 min, QC 15 min, publishing 15 min | Generous on purpose |
| Worker ranking weights | headroom 0.35, load 0.25, data locality 0.25, device fit 0.15 | Ties go to the lowest worker ID; a guess until benchmarked |

## Consequences

- Milestone 4 starts without waiting for measurements.
- The roadmap lists these in its table of values not yet confirmed.

## Added in Milestone 4

Implementing the scheduler needed a few more values the table above does not cover. They are defaults, not confirmed, and also configuration.

| Setting | Default | Notes |
|---|---|---|
| Scheduler pass interval | 5 s | `VE_EXEC_TICK_INTERVAL_SECONDS` |
| Tasks dispatched per pass | 50 | `VE_EXEC_DISPATCH_BATCH` |
| Notification delivery | up to 10 attempts, backoff 30 s doubling, capped at 10 min | `VE_NOTIFY_*`; after the last attempt a row stays visible as pending |
| Unknown failures | Go to HOLD, no retry | No worker can mark an unknown failure safe to retry yet |
| Timed-out tasks | Go to HOLD, no retry | The decision allows a retry only for task classes known to be safe; none is declared |
| Tasks start at | priority 50 (NORMAL) | `create_instance(priority=...)` |

