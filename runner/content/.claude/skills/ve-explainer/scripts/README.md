# Optional offline helpers

Both CLIs use Python >=3.10 standard library only, accept explicit `--input FILE.json` and write
to `--output FILE.json` (stdout when omitted), refuse to overwrite an existing output unless
`--overwrite` is passed, reject inputs larger than 1 MiB and non-finite numbers, and return:
`0` success, `2` invalid input or diagnostics, `1` unexpected I/O/runtime failure. Diagnostics
are structured `{path, code, message}` entries. Output is deterministic JSON with sorted keys.
Inputs are generic versioned JSON, not a Studio or engine schema.

## `plan_validator.py`

Schema version `1`: `units` object, and `scenes` with `scene_id`, `scene_type`, `narration`, the
15 generic fields in order, named `parts` with `role` `moving`/`fixed`, and `beats` carrying
`part_id`, `reference_part_id` (fixed part id or `world`), `action`, ordered `cue`/`end` words
that occur uniquely in narration, positive `duration_s`, matching finite `from_state`/`to_state`,
optional `[low, high]` numeric `bounds`, and a `checkpoint` (`label`, `0<at_fraction<1`, `state`).
Mechanism/process/transformation scenes need at least one beat and a moving part. Fixed part ids
cannot be beat targets and moving part ids cannot be references. Unknown fields/ids, ambiguous
or missing cues, end before/overlapping cue, impossible ranges, duplicate ids and missing/empty
fields produce diagnostics. It checks structure only, not scientific or visual truth.

Positive example: `examples/lever_plan.input.json`; expected result:
`examples/lever_plan.expected.json` (`status: ok`, one scene/part pair/two parts and one beat).

## `motion_math.py`

Schema version `1`: explicit `units` (`length`, `angle: degree`, `time`), `coordinate_system:
x_right_y_up`, `seed`, `frame_rate` 1..240, `frame_range`, optional `bounds`, named parts with
`role`, `pivot`, `anchor_offset`, and up to 100 motions. A motion has `part_id`, `start_frame`,
`end_frame`, `from`/`to` states (`translation` `[x,y]` and `rotation_deg`), `interpolation`
(`linear` or `smoothstep`), boolean `shortest_arc`, optional `follows` sequence link, and
constraints `pivot_invariant` / `monotonic` (`field` and `direction`). Frames are **end-exclusive**:
the motion covers `[start_frame, end_frame)`; samples include start, floor midpoint and final
in-range frame, while the exact frame-`end_frame` endpoint is reported separately at `t=1.0`.
Rotation is positive counter-clockwise; translation is finite 2D. `follows` requires the same
part, touching frames and matching previous end state. Fixed parts cannot be motion targets.
The helper performs exact interpolation and invariant checks only; it is not a physics solver,
renderer or engine DSL.

Positive fixture: `examples/lever_rotation.input.json` rotates a unit lever from `0` to `90`
degrees about fixed pivot `[0,0]` over frames `0..30` at 30 fps. Hand-computed checks:
frame 0 anchor `[1,0]`; frame 15 (`t=0.5`, 45 degrees) anchor
`[sqrt(2)/2, sqrt(2)/2] = [0.7071067812, 0.7071067812]`; frame 29 is 87 degrees; endpoint frame
30 is `[0,1]`. Expected output: `examples/lever_rotation.expected.json`. Negative fixture:
`examples/lever_rotation.negative.input.json` demands decreasing rotation for an increasing
0..90 motion and returns exit 2 with `monotonic.failed`.
