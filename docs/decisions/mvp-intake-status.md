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

## Four steps behind the status (added 2026-12-06, #212)

`status` is one word; a submitter that must tell a finished render from a passed check, an approval, and a published video also needs the steps apart. The reply therefore carries two additive fields, derived on each request like the rest:

- `stages`: `render`, `qc`, `approval`, `publication`, each with its own small set of values (listed in [Editorial Intake](../architecture/editorial-intake.md#status)). `render` covers the task that produces the video, whether it is a render or a transcode. `qc` is `passed` or `failed` only from a recorded verdict: a finished check without one is not a pass. `publication` follows the upload of the handoff and is `none` until a handoff exists.
- `output`: the produced video as `artifact:<id>@sha256:<hash>`, the form editorial already uses for asset references. No path, host, or platform address (the platform's video address is deliberately not returned).

Existing fields and values do not change meaning, so a reader of version 1 keeps working. One correction: a decision of `AUTO_APPROVED` (automatic private handoff) was not recognised and left such a production at `awaiting_approval` after its instance succeeded; it now gives `done`, with `stages.approval` saying `auto_approved` so it stays distinct from a person's approval.

These field names and values are our defaults and are not confirmed yet.

## Choices we have not confirmed

These are defaults from the implementing session: the status names, `approval.rejected` as `failed`, `done` meaning approved rather than published, and `BLOCKED` shown as `hold`.
