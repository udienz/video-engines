# PREPROD wave: validate in the isolated stack, summarise in one pull request

A PREPROD wave is a batch of changes that the isolated stack proves before production sees them.
The changes ship to PREPROD on their branches as soon as they are written; the wave ends with one
summary pull request, so the full check suite runs once for the batch instead of once per change.
This page describes the rule, the stack, and what a finished wave looks like. The rule itself lives
in `CLAUDE.md` under "PREPROD changes do not wait for a pull request".

## What the rule covers

Anything that only PREPROD runs: acceptance fixtures, the PREPROD Compose overlay, worker and
adapter behaviour exercised against the isolated stack. These may be committed on a branch and
deployed to PREPROD without a pull request.

The exception stops at production. A change that reaches `video-engines-prod`, the worker node, a
production image tag, a production Compose overlay or a migration still needs its pull request with
green checks before it is deployed. A summary pull request never deploys anything by itself.

## The isolated stack

PREPROD runs the same code as production against its own database, object store, credentials, queue
and ports, with no provider spend: the acceptance packages use fixtures, not real editorial work.
While a wave runs, network isolation denies PREPROD egress to the provider endpoint
(`make preprod-isolate`), which is removed with `make preprod-unisolate` before teardown.

Ports in use: PREPROD 65432 (Postgres), 65379 (Redis), 29000 (API), 29100 (worker gateway), 29443
(ingress), 29080. Production keeps 18000, 18100, 18443 and 18080.

## Acceptance packages

`scripts/preprod_fixture.py --style {2d,3d,animation}` submits a fixture package per style and
language: `PH-ACCEPT[-3D|-ANIM]-{ID,EN}-001`. A revision is accepted once, so a repeated run needs a
new revision number. Each accepted package must reach `SUCCEEDED` with its render done and its QC
passed; the counts per capability show which worker did the work.

The fixtures are the only way to prove a render style actually draws. A worker advertising
`media.render.3d` proves a claim; a fixture package proves a frame.

## Evidence a wave must produce

- Package outcomes per style and language, with the artifact digest and the workflow that was used.
- Reproducibility: the same package revision rendered twice gives the same video digest.
- Motion: frame hashes at two timestamps differ, so the shot is not a still.
- Repair and quarantine: a package that fails QC is repaired within its budget and, if it still
  fails, held in quarantine without stopping the rest of the stack.
- Cost on the host: idle memory per container and peak memory and CPU during a full render.

The 2026-12-17 wave is the reference: one universal render worker took all seven fixture packages
(45 `media.render`, 45 `media.qc`), the TTS worker took 15 `media.tts`, the 2D packages reproduced
one video digest across three revisions, the 3D package drew 1920x1080 and the animation package
1080x1920, a portrait 3D frame was repaired once and then quarantined, and the host went from four
worker containers (about 243 MiB idle) to two (24 to 25 MiB idle, 909 MiB at peak render).

## Finishing a wave

1. Run the acceptance packages and record the outcomes above. The record belongs in the workspace,
   not in this repository: it names real artifacts and hosts.
2. Tear the stack down with `docker compose down --volumes` after `make preprod-unisolate`, and
   confirm production is still healthy (`/readyz`, container count, recent error logs).
3. Open the summary pull request: the changes plus this evidence in the description. Merge it once
   the checks pass, and treat the wave as accepted for PREPROD only. Promotion to production is a
   separate release with its own overlay, manifest and rollback tag.
