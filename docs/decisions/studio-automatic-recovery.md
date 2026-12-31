# Bounded automatic recovery for Studio tasks

Status: accepted, 2026-12-20 (H01 / APO-01).

## Context

Production failures over 30 days were dominated by `input/needs_human`,
`render.bundle_invalid`, provider errors and three expired leases that were fenced and
recovered. The owner's one-click autofix already repairs deterministic gaps, but it requeues
every held task and raises `max_attempts`; connecting that directly to a loop would retry
permanent failures and owner decisions without bound. The router client also reported every
transient HTTP refusal as `acquire.router_http`, which the visual job retry allowlist does
not contain, so an exhausted client retry never received the job-level delayed retry.

## Decision

- `ve_api.studio.recovery` classifies a failed attempt from its stable failure class and
  reason code into transient, repairable, dependency, permanent, human or paused. Unknown
  reasons stay conservative.
- `autofix.apply(..., automatic=True)` requeues only tasks whose recorded reason is
  explicitly repairable, caps automatic requeues per task and attempts at an absolute
  ceiling, and writes `studio.recovery.requeued` with a state key so the same unchanged
  failure is never recovered twice. The owner action keeps its wider semantics.
- The same bounded pass runs on the Studio runner claim path and from the existing API
  lifecycle loop, so expired editorial leases and eligible repairs settle without a runner
  claiming and without a new service.
- The router client separates transient statuses (429, 502/503/504 and other 5xx except 501,
  408/425) from permanent ones, carries `Retry-After` for both the delay and HTTP-date forms,
  and never retries earlier than a valid hint. Visual asset jobs retry those codes after the
  provider hint when it is within the recovery horizon, and escalate past it instead of
  waiting or retrying prematurely.

## Consequences

An automatic pass cannot revive cancelled, superseded, paused or human-decision tasks, and
provider quota outages defer instead of multiplying AI calls. `render.bundle_invalid` was
owner-repaired when this was decided; it is now repaired automatically too, by rebuilding the
bundle from the stored scenes within the same limit (`STUDIO_REPAIRABLE` in
`ve_api.studio.recovery`). A package gate hold is still cleared by the deterministic repackage
when no document is missing. A retry budget that is exhausted still requires the owner's manual
retry.
