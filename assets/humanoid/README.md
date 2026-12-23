# Humanoid Low Poly v1

The four people a story may show: `humanoid-male-v1`, `humanoid-female-v1`, `humanoid-boy-v1` and `humanoid-girl-v1`. Each is a flat-shaded GLB with a skeleton and its own clips. The API registers them at start, and the package step gives them to every biped `figure` of a storyboard. How a choice reaches a video is in [Studio](../../docs/architecture/studio.md#the-people-of-a-story); the bundle fields are in [Render bundle](../../docs/architecture/render-bundle.md#people-with-a-skeleton).

## Approved design

The three sheets in `reference/` are the design. A change to geometry, faces, hair, clothes or proportions is compared with them first; a different look is a new style with a new name, not an edit of v1.

| Sheet | Locks |
| --- | --- |
| [`turnaround.png`](reference/turnaround.png) | Proportions and silhouette of the man from the front, side and back |
| [`characters.png`](reference/characters.png) | Face, hair and clothes of all four |
| [`poses.png`](reference/poses.png) | Idle, walk, run, jump, sit and point |

The sheets beside our renders: [turnaround](evidence/turnaround.jpg), [four characters](evidence/characters.jpg), [six poses](evidence/poses.jpg), [other clips](evidence/clips.jpg). [`actions.mp4`](evidence/actions.mp4) is a Remotion render of the production worker: six actions, the family in perspective, then recoloured clothes with accessories.

## What is in a file

| | Man | Woman | Boy | Girl |
| --- | --- | --- | --- | --- |
| Triangles | 3,824 | 3,944 | 3,606 | 3,556 |

Every file has 27 joints, 8 materials and about 1.0 MB. The four share one skeleton (names and hierarchy), so a clip is authored once and fitted to each body.

- Clips: `idle`, `walk`, `run`, `jump`, `sit`, `point`, `wave`, `look`, `talk`, `fall`, `carry`, plus `point-right` for a person who faces left.
- Colour slots: the materials `skin`, `hair`, `top` and `bottom`. Eyes, brows, shoes and other details keep their own colour.

`manifest.json` lists the files with their checksum, clips, slots and licence. The characters are our own work, MIT licensed like the code of this repository.

## Rebuild

```bash
python3 assets/humanoid/build.py --sculta /path/to/sculta --blender /path/to/blender [male female boy girl]
```

1. Sculta 0.4.7 evaluates `sculta/<name>.sculta` with the shared `lib`, `body` and `shirt` or `tee` parts and writes a static GLB, one named node per body part.
2. Blender 4.5 LTS, headless, runs `rig/rig_humanoid.py`: metres, one skinned mesh, weights, clips, final GLB. The scene is kept in `rig/*.blend`.

Then write the new `sha256`, `bytes` and `triangles` into `manifest.json`; `tests/integration/test_visual_humanoids.py` fails until they match. Rendering needs neither tool. Never pass a finished GLB through Sculta again: it writes static models and drops the skeleton.

## Use another character

Import a GLB in Visual Asset Studio, approve it, and choose it in the Characters tab. It needs one skin, a clip named `idle`, no glTF extensions and no morph targets; name the other clips and materials as above to get actions and colours. An action it lacks is played by the approved character. The rule is `packages/contracts/src/ve_contracts/humanoid.py`.
