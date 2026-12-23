# Compose a Studio scene

Write every storyboard entry as an object with `narration` and `compose` when a reviewed template cannot fit the whole video. Match the narration in `scenes.json`. Full 3D visual plans can also select `compose@1` for individual shots. Use the shared [validator](../../scripts/compose_scene.py) to check concrete values.

| Scene field | Contract |
| --- | --- |
| `projection` | `flat` for cartoon-2d and `layered` for cartoon-2.5d in bundle v5. Use `perspective` for Full 3D in bundle v6. |
| `background` | Six-digit hex color. |
| `ground` | Optional `{"color":"#RRGGBB"}` plane at y=0 in layered or perspective. |
| `camera` | Optional. Flat supports static, pan and zoom with center and zoom poses. Layered and perspective support orbit, dolly, fly and static. |
| `objects` | 1 to 60 objects with unique IDs, geometry, and optional transform or parent. Put parents before children and limit hierarchy depth to four. |
| `motions` | 0 to 120 motions targeting existing objects. Use `t: [start,end]` in shot fractions or `sentences: [start,end]` as zero-based boundaries. Omit both for the whole shot. |

Use world coordinates with y up and degrees for rotations. Flat and layered frames are ten units tall with width scaled to the aspect ratio. The caption covers y −2.8 to −3.5 in portrait and −3.4 to −4.5 in landscape, so keep labels, subjects and moving parts above that band; only scenery may pass behind it. `python3 scripts/caption_zone.py videos/<video_id>` names the objects that do not. A portrait `perspective` frame is narrow: its half width at the target is distance × tan(fov/2) × 0.5625, about 2.1 units at distance 10.5 with fov 40. Keep arrows and labels inside it and a solid subject's radius well under it; the same script names what is cut off or hidden. In flat scenes z determines draw order. Layered scenes use z from −30 to 5. Perspective coordinates are bounded to ±50.

| Objects | Relevant fields |
| --- | --- |
| Box, rect, plane | `size`; boxes can set `segments` for bending. |
| Sphere, circle, ellipse | `radius`; ellipses use two radii. |
| Cylinder, cone, capsule, torus | Radii and heights as applicable. Torus uses `tube` and requires layered or perspective. |
| Polygon, line, arrow, rod, label | `points`, endpoints and width, or plain `text` and `font_size`. |
| Figure | `body` (biped, quadruped, bird or blob), height, palette, face, accessory and facing. Up to eight per scene. |
| Model | Perspective only. Reference a registered SHA-256 with `model` and include exactly the referenced hashes in the v6 shot's `models`. |

| Motions | Behavior |
| --- | --- |
| `keyframes` | Interpolate position, rotation, scale, opacity or color with ordered keys and an optional easing curve. |
| `oscillate`, `spin` | Add periodic displacement or rotation. Oscillation supports phase and damping. |
| `orbit`, `path` | Move around a center or object, or along explicit points. |
| `bend` | Deform a box, cylinder or capsule with at least four segments. Use a linear or quadratic profile, axis, amplitude, period, phase and damping. |
| `follow` | Track a leader's center or top, including bend at the top. |
| `action` | Animate a figure, for example run or look. Use a path or position keys to move it across the scene. |

Base keyframes on the same target and property cannot overlap. Follow cannot overlap orbit or path on the same target. Use zero-duration cuts. The validator reports an invalid field by path.

## Examples

- [Wind on a tower](../../tests/fixtures/compose-scene/valid/s2.json) uses a segmented box, bending and arrows to show the top move while the base stays fixed.
- [Pendulum cutaway](../../tests/fixtures/compose-scene/valid/s5.json) uses a transparent tower and damped oscillation attached to the tower.
- [Damping comparison](../../tests/fixtures/compose-scene/valid/s6.json) shows two towers under the same excitation with different damping.
- [Mouse deer in portrait](../../tests/fixtures/compose-scene/valid/flat.json) uses a running quadruped, farmer and river.
- [Forest in landscape](../../tests/fixtures/compose-scene/valid/layered.json) uses three depth layers, a bird path and a dolly camera.
