# One-tap Telegram decisions for notifications

Status: accepted, 2026-12-20 (APO-02).

## Context

The notification outbox already told the owner that a task was held or a video needed a
decision, but acting on it meant opening the dashboard. The roadmap asks for one-tap actions
from the same Telegram chat while keeping the web authoritative. A Telegram callback is
untrusted input: the bot token is shared, messages can be forwarded, buttons outlive the state
they describe, and a tap can be retried by accident or replayed. The engine must never accept a
free-form command from chat.

## Decision

- The API polls `getUpdates` instead of exposing a public webhook. The bot stays reachable
  without an ingress route, certificate, or firewall change, and a deployment that does not
  configure notifications simply never polls.
- An application user links a Telegram account with a one-time code created in the dashboard
  (Settings > Notifikasi > Tautan Telegram) and sent to the bot as `/link CODE`. The code is
  stored as SHA-256, expires after 10 minutes, is single use, and only links an active
  `owner`. Revoking the link deletes the mapping; the next tap is refused. Only the configured
  owner chat is answered, so a forwarded message in another chat does nothing.
- A delivered notification creates one `telegram_action` row per offered action. The row binds
  the notification, action name, entity type and id, the target's fencing value (task
  generation or Studio attempt count), the deployment environment, and an expiry of 24 hours.
  The inline button carries only a random token; its SHA-256 is the lookup key. There is no
  action name, id, or environment in the callback data to tamper with.
- A tap is validated under `FOR UPDATE` in one transaction: known token, unused, unexpired,
  same environment, linked active owner, and the target still in the state and generation the
  message described. Only then does the allowlisted server action run through the same domain
  function as the web route, so its own audit event and state transition are identical. The
  same transaction marks the action used, stores the actor and result, and appends
  `telegram.action.used`. Refusals append `telegram.action.refused` with a stable reason code
  and execute nothing.
- The first slice offers retry for held workflow tasks (`task.hold`, `task.hold_reminder`) and
  retry for held Studio tasks (`studio.video_failed` with `source = task`). Approval, revision
  and deferral buttons follow when their notification triggers and destination scope are
  defined. Web routes remain the authoritative equivalent and are never removed.

## Consequences

A tap cannot act on a task that moved on after the message was sent, and a database restored
from an older backup contains no reusable button token. Notifications whose payload has no safe
one-tap action get no keyboard, and an unknown callback is answered without touching state.
The bot token remains a secret in Vault (`notify.telegram_bot_token`); it is read by the API and
the orchestrator, never logged. The polling loop is part of the API process, so no new service
or scheduler is introduced.

Known limits: Telegram delivers updates at least once, so the unused-action and generation
checks are the replay guard rather than delivery order. The message is not edited after a tap,
so the button remains visible until the message scrolls away; tapping it again shows "sudah
dipakai". Text replies other than `/link` are ignored, and the bot never executes shell or
arbitrary commands.
