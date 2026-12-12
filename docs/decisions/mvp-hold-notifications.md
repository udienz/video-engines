# MVP HOLD Notifications

- Status: Accepted
- Decision date: 2026-12-01
- Scope: How the owner learns that a task entered HOLD
- Issues: decided in #54; implemented in #69
- Applies: [MVP Worker Failure and Recovery](mvp-worker-failure-recovery.md) (HOLD needs human action)

## Decision

We chose **a notification table with pluggable senders, Telegram first**.

- When a task transitions to HOLD, the Orchestrator writes a notification row in the same transaction. A restart or outage cannot lose it, and it is auditable. Alerts derived from metrics are not used for this: scrapes lag and alerts can clear unread.
- A sender delivers pending rows. A generic webhook sender and a Telegram sender are the first two. The Telegram bot token is a secret file ([secret handling](mvp-secret-handling.md)); the chat ID is configuration.
- The message carries the workflow key, task ID, reason code, and a dashboard link. It never carries media names or content.
- One message per HOLD, and one reminder after 24 hours while the task is still held. Both are configurable and not confirmed by measurement.
- With no channel configured, rows stay pending and nothing else is affected. Another channel is a new sender, not a redesign.

## Alternatives we rejected

- **Dashboard only**: HOLD would go unnoticed until someone opens it.
- **Public ntfy topic**: a topic name is the only protection.
- **Email**: needs an SMTP relay and is easy to miss.

## Consequences

- The owner creates the Telegram bot once and gives one token and one chat ID. Until then, notifications stay pending.

## Status

- 2026-12-01: the Telegram bot exists. Notifications still stay pending until its token and the chat ID are entered: the token as the secret file `ve_notify_telegram_bot_token` (`make secrets SECRETS_ARGS=--external` prompts for it) and the chat ID as `VE_NOTIFY_TELEGRAM_CHAT_ID`. The Compose topology does not mount that secret into the Orchestrator yet, so the first delivery also needs that wiring.
- Telegram sees the message text, so the message stays free of content.
- 2026-12-12: the same table and senders now also carry Studio messages (video accepted, failed, published, schedule ran, schedule missed) and the owner's test message. The policy above holds: a row in the transaction of the event, a `dedupe_key`, ids and reason codes only. Studio messages are in Indonesian. A HOLD in the render workflow of a Studio Video is sent as `studio.video_failed` instead of `task.hold`, so one event is one message. The list and the dedupe keys are in [Studio](../architecture/studio.md#telegram-messages-about-studio-videos).
- 2026-12-01: the Compose topology now passes the token to the Orchestrator when the secret file exists (the Makefile adds `compose.telegram.yaml`), and `VE_NOTIFY_TELEGRAM_CHAT_ID` from `.env` (issue #83). No message has been delivered on the owner's host yet.

