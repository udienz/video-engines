# PREPROD evidence: shrinking an over-budget catalog model

Recorded 2026-12-27 in the Visual Lab (PREPROD), API image `rc-a434fcb` (commit `a434fcb9`).
The behaviour is described in [Acquiring visuals](../../architecture/visual-acquire.md). Nothing was
published: the destination has automatic private upload off and the lab has no publication record.

## The model

Poly Haven `namaqualand_cliff_02`, CC0 1.0, 1k glTF variant with 5 files.

| | Source | After the shrink |
|---|---|---|
| Triangles | 194,080 | 45,000 (contract limit 50,000) |
| SHA-256 (start) | `c179fae499f6` | `940455577aea` |
| Size | not recorded | 5,786,484 bytes |

Hullyeah 0.4.0, 1,295 seconds, one run, colour difference 2.9. The asset manifest keeps the licence,
the page URL, the files and the source verification next to `acquired.optimization`.

The same four angles rendered with Jolteon, source on top and shrunk model below. Fractures and
texture look the same. The thin side view and the dark back view are how the scan is made (an open
surface), in the source as much as in the result.

![Source and shrunk model from four angles](compare.jpg)

## It did not block other work

- The demand moved to `model_optimizing` at 10:28:41 UTC and the package task of the same Video was
  queued at 10:29:04 UTC.
- The engine started at 10:30:04, after the resource gate saw free CPU, and ran at `nice` 10.
- `/readyz` answered in 0.23 seconds during the run.
- The lab API container has a 512 MiB limit. It reached 498 MiB during the run with no OOM kill
  (`memory.events`: `max 235`, `oom_kill 0`). That is little headroom: raise
  `VE_VISUAL_LAB_SERVICE_MEMORY` before shrinking a larger model there.

## The model in a rendered Video

Lab Video `kekar-batuan-uji4` names the asset (`asset:namaqualand-cliff-02-94045557`) for its three
scenes. The render bundle holds `models/940455577aea….glb`; the workflow steps `narrate`, `check`
and `render` succeeded; the output is H.264 1080 × 1920 with AAC, 16.9 seconds.

![Six frames of the test Video](video-frames.jpg)

## Limits of this run

- The visual check refused the model for a first, stricter wording ("deep open fractures splitting
  it into separate blocks", `model.detail_missing`). It passed for "open joints". The approval was
  then run by hand with the same functions the automatic path uses (`looks.check`, then
  `registry.change_status`). Automatic binding after a shrink is covered by
  `test_a_catalog_model_over_the_budget_is_shrunk_on_its_own_lane`, not by this run.
- The judge was a temporary free model, because the lab router had no balance (HTTP 402). The image
  provider answered 402 as well, so the test Video shows the model in every scene.
