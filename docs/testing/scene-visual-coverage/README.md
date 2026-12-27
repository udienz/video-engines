# PREPROD evidence: visual coverage of each scene

Recorded 2026-12-27 in the Visual Lab (PREPROD), API image `rc-a434fcb` (commit `a434fcb9`), with a
runner bundle built from commit `0076555d` of this change. The behaviour is described in
[Visual coverage of a scene](../../architecture/studio.md#visual-coverage-of-a-scene). Nothing was
published: the lab has no publication record.

The model is the already shrunk catalog asset `namaqualand_cliff_02` (`940455577aea`, 45,000
triangles, see [Catalog model shrink](../catalog-model-shrink/README.md)). The shrink was not run
again.

## Runs

Each lab Video has three scenes. "Mixed" binds the model to S1 and S2 and asks for an AI picture in
S3.

| Video | Image providers | Result |
|---|---|---|
| Mixed, runner bundle before the fix | primary and fallback answer 402 | Held: `no scene has a picture; run scripts/scene_photos.py or scripts/scene_images.py`. 6 image requests. |
| Mixed | primary and fallback answer 402 | Held: `no visual for S3: ... HTTP 402 ...; no approved 3D model is bound to it. Add a picture to the scene or approve a model for it in Studio, or restore an image provider, then retry the package`. 2 image requests. |
| Model only | primary and fallback answer 402 | `AUTO_ACCEPT`, `approved_for_handoff`, the model in all three scenes. 2 image requests. |
| Mixed, the held Video retried | primary out of budget, fallback works | `approved_for_handoff`: the model in S1 and S2, an AI picture in S3. |
| Image only | primary out of budget, fallback works | `approved_for_handoff`, three AI pictures. |

The 402 answers came from a stub server on the lab host, with the lab's image addresses pointed at
it for those runs. For the last two runs the primary was the appverse route, which really is out of
budget (it answers HTTP 422 `Budget has been exceeded!`), and the fallback was QwenCloud; the stored
pictures name the fallback model, `qwen-image-3.0-pro`. The original routes were put back afterwards.

## Rendered Videos

The narration, render and QC steps of all three approved Videos succeeded. Each output is H.264
1080 × 1920 with AAC, 16.9 seconds. The `media.qc` report of each, written by the render worker,
has the verdict `PASS`: readable, video and audio streams present, known duration, 1080 × 1920,
H.264, AAC, and the file decodes. These checks are technical; the pictures were compared with the
narration by looking at the frames below.

Three frames of each: mixed (top), model only (middle), image only (bottom).

![Frames of the mixed, model-only and image-only Videos](frames.jpg)

## Limits of this run

- The held reason also carries the generator's own lines for S1 and S2 before the final sentence,
  although those scenes show their model.
- No run had a real provider answering 402: the stub stood in for it.
- Lending a picture between scenes about the same subject is covered by
  `tests/unit/test_scene_images.py`, not by a lab run.
