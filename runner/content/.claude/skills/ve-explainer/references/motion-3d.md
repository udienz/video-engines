# 3D and organic motion

## Scope

Organic-detail motion for 3D, 2.5D and hybrid plans: recursive branching, velocity-field flow maps and explanatory particle systems. Use only when the process is a recursive structure, directional field or visible tracers.

## When to read

Once before planning scenes when a 3D, 2.5D or hybrid plan needs organic templates, branching growth, flow maps or explanatory particles. Pure 2D uses `references/motion-and-animation.md` only.

## Supported techniques

3D/2.5D/hybrid motion and organic catalogue templates. Schematic only unless stated; full ledger and proof boundaries remain here.

Use these only when the process is a recursive structure, a directional field or visible tracers,
and state whether the picture is schematic or physical. Checked installed contract on worker
image `video-engines/worker-render:rc-0c1654c-universal` (engine revision `0c1654c`): version-6
3D catalogue templates `fractal_growth@1` and `particle_flow@1`, both deterministic procedural
scene-3d templates, not measurements or simulations.

### Fractal branching

- Intent and trigger: show recursive branching growth where the trunk stays fixed and branch
  orders appear in sequence (root network, river distributary schematic, bronchial or plant
  topology). Do not use for a single non-recursive branch.
- Contract parameters (`fractal_growth@1`): `background` enum `night|dusk|paper` (default
  `night`), `depth` integer 2..7 (default 6), `angle_deg` number 12..50 (default 29), `ratio`
  number 0.45..0.76 (default 0.69); shot `area` full or image; default orbit camera angle
  -0.27..0.27 rad, distance 9.5..8.7, height 2.1..1.3. These are installed template bounds, not
  skill-global limits or measured facts to copy into narration.
- Behavior: the root trunk starts at fixed [0,-1.55,0], length 1.2, angle 0; every branch makes
  two children at plus/minus `angle_deg`, length times `ratio`, to `depth` levels (at most
  2^depth-1 segments). Progress drives `k=clamp(progress*depth - level + 0.65)` so orders grow
  in sequence; outer two levels are green, inner levels amber. Bundle `seed` is accepted but the
  component ignores it: no randomness or species-specific variation exists.
- Support predicate: host advertises `fractal_growth@1` and `3d-templates` and accepts a
  version-6 bundle shot with valid parameters. **RENDER PROOF** on the checked worker exists for
  one 1080x1920 30 fps 7.0 s silent clip (foreground pixels 6,557 to 65,845, width 40 to 784 px,
  height 167 to 773 px, green tier first at frame 118, trunk base x drift 0.24 px); other
  parameter values remain untested.
- Limits and fallback: schematic topology only, not a biological organism or species claim.
  Camera orbit is built into the template and may co-move with growth; judge growth by branch
  extent/topology and fixed base, not zoom alone. Keep labels clear of the canopy. If the
  template is unavailable, use a labeled 2D recursive diagram with sequential branch states and
  the same fixed trunk; never substitute camera zoom for growth.

### True flow maps

- Intent and trigger: show a vector velocity field advecting a texture or tracer so direction
  and speed come from the field (wind, water, heat transport). Trigger only when narration
  depends on field direction or speed.
- Checked path: **NOT SUPPORTED ON CHECKED PATH** for velocity-texture UV advection. Installed
  renderer contracts and source (bundle versions 1-6, scene-3d catalogue) expose no velocity-map
  input, channel/unit definition or UV-advection component; no verified host consumes a velocity
  texture. `particle_flow@1` is a stylized particle field, not a true flow map.
- Fallback: use an explicit coherent schematic field with moving arrows or `particle_flow` modes
  on an existing layer, state direction and relative speed against a fixed reference, and label
  it illustrative schematic. Never claim fluid simulation, advection proof or measured velocity;
  do not reverse a water direction arbitrarily.

### Explanatory particle systems

- Intent and trigger: show finite visible tracers moving through a medium (airflow, diffusion,
  vortex, rising heat) where count, direction and extent explain the process.
- Contract parameters (`particle_flow@1`): `background` enum `night|dusk|paper`, `mode` enum
  `airflow|diffusion|vortex|heat` (default `airflow`), `speed` number 0.1..3 (default 1), `count`
  integer 16..500 (default 146); shot `area` full or image; same default orbit camera. Positions
  are deterministic functions of particle index and progress; `seed` is ignored.
- Meaning by mode: `airflow` moves particles left to right with sinusoidal lateral offset;
  `diffusion` expands from a central origin over time (radius 0.1 to 1.55); `vortex` circles a
  vertical axis at radius 1.3 plus/minus 0.38; `heat` rises from lower to upper field with
  slight lateral wobble and red-to-pale color. Tracers are instanced icosahedra, not mass-
  conserving fluid particles.
- Support predicate: host advertises `particle_flow@1` and `3d-templates`; contract and engine
  source are verified, **RUNTIME NOT TESTED** in this stage (the one clip was spent on fractal).
  Require named mode, finite count within contract, direction/relative speed and static
  reference; keep labels clear of the particle path.
- Limits and fallback: schematic only; no source/sink physics, density/occlusion measurement or
  fluid simulation claim. If the template is unavailable, use sequential arrow or particle
  schematic layers on 2D with identical direction and causal order; decorative moving particles
  never replace subject motion.

## Unsupported or unproven on this path

Rigged deformation, physically accurate fluid/wave simulation, unrestricted physics, automatic
contact solving, per-beat camera changes, true velocity-map flow advection and sub-frame text
alignment are not assumed unless the host reports them. A plan beat or engine name does not
prove runtime motion. Procedural scene-3d catalogue templates are schematic; do not present
their output as measured simulation or species-accurate biology.

## Steps

1. Decide whether the process is recursive growth, a directional field or finite tracers, and label the picture schematic or physical.
2. Check the support predicate and exact parameter bounds before promising runtime output.
3. Name direction, relative speed, fixed reference and visible extent; keep labels clear of the moving region.
4. State proof boundary and untested cases honestly; use the fallback when the template or host support is missing.
5. Record unsupported frame or simulation claims in Limitation; never substitute decorative particles for subject motion.

## Failure and fallback

If the template or host support is unavailable, use labeled 2D recursive diagrams with sequential branch states, coherent moving arrows, or sequential arrow/particle schematic layers in the same direction and causal order. Never claim a fluid simulation, measured velocity or species-accurate biology, and never replace growth with camera zoom.
