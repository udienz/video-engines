# Remotion and HyperFrames are separate backends, not clones

Date: 2026-12-19. Owner decision.

## Context

Plan §27 (2026-12-18) asked for renderer feature parity: both backends first-class, with equivalent
production capability, visual intent and quality, and a Wave E2 that closed the gaps between them.
That framing made every feature one backend lacks a defect of E2, and it invited porting features
only to make the columns of a matrix match.

The two backends still differ where their runtimes differ: the animation composition (version 5
story bundles) exists only in the Remotion project, and each backend draws a 3D scene through its own
renderer. Both are production-grade; they are not interchangeable implementations of one program.

## Decision

- Remotion and HyperFrames remain first-class. Neither is a reduced or fallback mode.
- Parity is not a goal and pixel equality or PSNR is not an acceptance gate. Visual intent and
  production quality are compared, not bytes.
- What a backend can draw is its own advertised capability list. A feature one backend does not
  draw is a capability difference, documented in
  [renderer-capabilities](../architecture/renderer-capabilities.md), not a defect to port away.
- A Studio package asks for `auto`, `remotion` or `hyperframes`. `auto` is resolved by the worker
  from the capabilities it carries, in the operator's order; an explicit request is never swapped
  for another backend. A bundle no enabled backend draws fails by name
  (`render.capability_gap`), with the missing features and the backends that were checked.
- The owner sees the capability list, availability, the chosen backend, the reason and the
  available alternatives in Studio, and can pick another backend without a redeploy.
- Feature porting happens when a production need cannot be met otherwise, not to fill a matrix.

## Consequences

- E2 closes when both backends are usable in PREPROD, their capabilities are verified on
  representative fixtures, selection and recovery work through Studio and the Scheduler, and the
  owner can judge quality. A missing feature on one backend does not fail E2 while the other meets
  the production need without a downgrade.
- The worker advertisement is the single source of truth for both the server gate and the UI, so a
  new renderer image changes what Studio offers without a frontend change.
