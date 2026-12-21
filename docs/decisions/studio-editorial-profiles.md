# Studio Editorial Profiles

- Status: Accepted on 2026-12-21 (I02, VE-FUTURE-020)
- Scope: how the owner reuses editorial and production choices across Create Video and schedules
- Design: [Studio, "Built in I02: editorial profiles"](../architecture/studio.md#built-in-i02-editorial-profiles)
- Issue: [#535](https://github.com/udienz/video-engines/issues/535)

## Decision

We decided that an editorial profile is a separate `studio_profile` row on one existing
`studio_preset`, not a new configuration system. The profile holds only values that a downstream
consumer already reads: category, editorial instructions, target duration, visual style,
production skill, destination, language, and mode. One server-side resolver applies preset
defaults, then the profile, then the explicit request or schedule values, for manual and scheduled
admission alike.

The request or schedule keeps the resolved snapshot and the `profile_key` it came from. Editing,
archiving, or duplicating a profile never rewrites existing work; the schedule reapply endpoint is
the only explicit propagation, and it never activates a paused schedule.

## Why

The owner asked to stop retyping the same category, style, duration and instructions on every
Video and every schedule, with the four fixtures (Science Shorts, Science Documentary, Nusantara
Storytelling, Applied Physics) as the shapes to support. Putting profiles in the preset files would
have let the editor's preset synchronization overwrite or deactivate owner work, and a second
configuration subsystem would have duplicated the existing preset and preflight contracts.

## Alternatives considered

1. Profiles as overrides on `studio_preset`. Rejected: the preset sync owns that table and would
   silently deactivate owner rows when an editorial file disappears.
2. Copy profile fields into the request body contract. Rejected: `studio-request.v1` is released;
   a query parameter on the owner-only endpoints plus the stored snapshot keeps the contract
   compatible and lets old clients keep working.
3. Voice, caption style and renderer fields now. Rejected for this change: they belong to the
   Video's voice profile, the workflow definition, and the render bundle respectively, so a
   profile field would have no consumer yet.

## Consequences

- A preset that the editorial sync deactivates leaves its profiles intact; they refuse new work
  with `studio.profile_preset_inactive` until the preset returns or the owner picks another base.
- Two profiles on the same preset are allowed; they are distinguished by a generated stable
  `p_` key, never by the title.
- Existing requests and schedules keep `profile_key` null and behave as before.
- Rollback: migration `0036` is additive and has an explicit downgrade that drops the nullable
  columns and the table; leaving the table in place while reverting the API is also safe because
  the old code never reads it.

## Changelog

- 2026-12-21: Accepted; migration `0036`, profile endpoints, resolver, schedule reapply, Dashboard
  management and selectors, and the fixtures in integration tests and PREPROD acceptance.
