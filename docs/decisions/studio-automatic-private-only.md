# Studio Automatic Videos Upload as Private Only

- Status: Accepted (a default we set on 2026-12-12, not confirmed by the owner yet)
- Decision date: 2026-12-12
- Scope: how far a Studio Video runs without a person
- Amends: [Automatic Private Publishing](mvp-automatic-private-publishing.md), for Studio Videos
- Design: [Studio, "Autonomy: stop_at and the schedule switch"](../architecture/studio.md#autonomy-stop_at-and-the-schedule-switch)

## Decision

We decided that no human gate stands between a Studio Video and its publication step, and that the publication step itself stays as [Automatic Private Publishing](mvp-automatic-private-publishing.md) left it: an automatic upload is private, and making a video public or unlisted needs a person.

- A Video a schedule or a request token makes in mode `automatic` (`gate_policy.stop_at = publish`) runs from script to the existing automatic private upload (`auto_private`) with no approval.
- A Video the owner asks for in the dashboard (`stop_at = ready`) runs the same way to "siap terbit" and stops at the publish approval in the Terbit tab.
- Public stays human. The managed setting `studio.publish.privacy` accepts only `private`; any other value is refused with 422 `studio.publish_privacy_not_allowed`, and the automatic upload refuses to run if a different value is stored by other means (`auto.privacy_not_private`).

## Why

The rollout plan (D1) proposed letting the owner switch Studio uploads to `unlisted` or `public` in the dashboard. Doing that without a person would remove the guard that keeps a bad video off the channel, and the database constraint on `approval` (`ck_approval_auto_policy`) forces automatic decisions to private on purpose. We kept the constraint and the human gate for public and unlisted videos, and removed only the gates before the upload.

## What allowing `unlisted` or `public` later would need

Not built; a follow-up, each step its own reviewed change:

1. A new decision record that replaces this one, with the owner's explicit confirmation.
2. A migration that changes `ck_approval_auto_policy` and the publication trigger, and the forced visibility in the publisher for an `AUTO_APPROVED` upload.
3. `studio.publish.privacy` accepting the new value, and tests that fail when either guard is removed.

## Consequences

- Nothing goes out until the owner turns on `auto_private` for a destination and turns a schedule real ("Nyalakan jadwal sungguhan"). Until then a `publish` Video waits at the publish approval and the owner gets a `studio.ready_to_publish` message.
- A request token is not limited to a brand: it may name any active preset, and its automatic Video gets `publish` for that preset's brand, as [#162](https://github.com/udienz/video-engines/issues/162) accepted. A leaked request token can now make Videos that upload privately on a destination with `auto_private` on. Nobody outside the channel sees them; the cost limits (`studio.cost.*`) still hold the AI tasks back.
