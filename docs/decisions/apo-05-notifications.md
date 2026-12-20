# Telegram delivery preferences (APO-05)

Status: proposed, 2026-12-20. Extends [Telegram control](apo-02-telegram-control.md).

Owner settings use the managed string transport and audit trail. Null resets a key to
its displayed server default. The API rejects invalid values with setting.invalid and
a field hint. Settings > Notifications exposes the same values for editing and reset.

- notify.critical, action, failure, publication, recovery and completion are booleans
  initially true. The last two include ordinary recoveries and completions in summaries.
  Critical capability restoration follows critical. Existing messages remain immediate.
- notify.daily, weekly, quiet and repeat are booleans initially false. This preserves
  existing delivery and the single HOLD reminder until explicitly changed.
- notify.timezone accepts an installed IANA zone (Asia/Jakarta). daily_at and weekly_at
  use local HH:MM (07:00). weekday uses ISO weekday names in English (Monday).
  quiet_start uses HH:MM (22:00), quiet_hours uses whole hours 1 through 23 (8).
  A duration avoids ambiguous equal endpoints. Critical alerts and test messages bypass it.
- exec.hold_reminder_seconds retains the positive execution interval (normally 86400).
  Repeat uses this interval over the same unresolved episode.

Summaries cover the previous local calendar day or Monday through Sunday. Current
decisions are a snapshot at generation. No inference, external metrics or cost estimates.
The scheduler catches up within the scheduled local day. Delivery uses the existing
retry budget. Telegram cannot guarantee exactly once if the process dies after remote
acceptance before database commit.

Weekly duration averages successful active workflows with both timestamps in order.
Recorded spend sums only actual Studio charges in the period. Missing observations
are omitted. Requeue counts use H01 audit events and show the current task outcome.
Publication counts reflect the latest stored attempt state by update time.
The query budget is five seconds per aggregate. Each digest goes only to its
configured Telegram destination. Quiet hours and category filters leave webhooks active.

To roll back, disable both digests and repeat, then reset the other preferences.
Before downgrading the scheduler, drain pending digest and capability restoration rows
with the current version. Older formatters cannot read those kinds. No migration is needed.
