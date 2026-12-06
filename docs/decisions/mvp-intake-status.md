# MVP Intake Status for Submitters

- Status: Accepted
- Decision date: 2026-12-06
- Scope: How the sender of a package learns what happened to it after the handoff
- Issues: decided in #187; implemented in #188
- Amends: [MVP Editorial Intake](mvp-editorial-intake.md) and [Editorial Intake](../architecture/editorial-intake.md), which said there is no status query
- Related: [Intake Reachable from Outside](mvp-public-intake.md), [Workflow Lifecycle](mvp-workflow-lifecycle-and-operations.md)

## Context

After the handoff the only answer was the receipt. The editorial scheduler could not tell a production that is rendering from one that is stuck, so it would resend blindly or leave stuck packages unnoticed. The engine already records every production in `intake_record` and its workflow instance.

## Decision

The submitter asks, the engine answers, and nothing is stored for it. The status is derived on each request from the workflow instance, its tasks, and the owner's approval.

- **Route:** `GET /v1/intake/{package_id}/{revision}`, with the submitter token. A package the credential did not send gives the same `404 intake.not_found` as a package that does not exist.
- **Polling, not callback.** The engine calls nothing, so editorial opens no inbound port. A callback can be added later.
- **Values:** `accepted`, `in_progress` (with `stage` `rendering` or `checking`), `awaiting_approval`, `hold`, `done`, `failed`, `cancelled`. Finer detail stays in the dashboard.
- **Reasons:** `hold` and `failed` carry `reason_code` when it is an identifier (`[a-z][a-z0-9_.-]*`), and a fixed short `message` per status. Nothing else from the engine's records is returned, so no secret, URL with a key, or stack trace can leak.
- **Not found is the only case where resending is right.** Every other status means the engine has the package.
- **Owner side:** `GET /v1/owner/instances?package_id=` lists the productions of one package (the open question in #168).
- The route is covered by the forwarding rules and rate limits of [Intake Reachable from Outside](mvp-public-intake.md).

## Mapping

| Status | Workflow facts |
|---|---|
| `hold` | Any task is `HOLD`, or the instance is `BLOCKED` (`workflow.blocked` when no code is recorded) |
| `failed` | Instance `FAILED` without a held task; or the owner rejected the video (`approval.rejected`) |
| `cancelled` | Instance `CANCELLED` |
| `awaiting_approval` | Instance `SUCCEEDED`, no owner decision yet |
| `done` | Instance `SUCCEEDED`, latest owner decision `APPROVED` (publishing is tracked apart) |
| `accepted` | No task has started |
| `in_progress` | Otherwise; `checking` once a `qc` task has started, else `rendering`. `CANCEL_REQUESTED` stays here until the cancel is confirmed |

## Choices we have not confirmed

These are defaults from the implementing session: the status names, `approval.rejected` as `failed`, `done` meaning approved rather than published, and `BLOCKED` shown as `hold`.
