# VE Explainer: standalone rules

Read this only when no host contract (for example Studio's `.studio/task.json` and `templates/studio-files.md`) names the fields, engines and assets. A host contract wins over everything here.

Unless a host supplies another contract, provide these 15 fields in this order for every scene (hosts may map names/limits; this skill adds no required scene field):

| Field | Required information |
|---|---|
| Scene identifier | Unique name or number |
| Narration | Spoken text |
| Learning objective | What the viewer learns |
| Visual subject | Objects or relationships shown |
| Representation | 2D, 2.5D, 3D, footage or still |
| Environment | Physical or illustrative setting |
| Asset description | Geometry, material, texture, parts |
| Viewpoint | View making mechanism understandable |
| Initial state | Visible before motion |
| Motion beats | Changes, direction, narration cues |
| Final state | Visible after motion |
| Capability requirements | Needed capabilities |
| Engine recommendation | Optional suitable engine/combination |
| Factuality | Documentary, conceptual, illustrative or schematic |
| Limitation | Unsupported or uncertain capability |

## 9. Engine capability selection

Engine-independent, capability-aware: name capabilities per scene; recommend engines only when useful; never require all engines, assume one installed or promise unsupported capability. Specify generic behavior (move part about pivot, translate layer, clip to boundary, reveal region); invent no API/flag/field/primitive. Decide per scene and record in Representation, Engine recommendation, Motion beats, Limitation:

1. **Objective and causal change:** what must be understood and which state changes; none means establishing, evidence or comparison, not mechanism.
2. **Representation and view:** 2D for diagram clarity, 2.5D for independent layers/depth, 3D for shape/volume/spatial relations/joints; hybrid allowed. View exposes moving parts. Load matching module, adaptive-hybrid for multiple representations/mixed engines, and section 1 supplements.
3. **Asset reuse:** licensed detailed asset over generic primitive; procedural creation only when supported and none fits; keep moving parts/layers separate and consistent.
4. **Required capabilities:** only shape, mesh conditioning, surface/material, terrain, parts/rig, layers, composition/render; fewest engines supplying a need (one or none valid); record capability/artifact/prerequisites, no forced chain.
5. **Action beats:** initial state, trigger, moving element, direction/axis, target/final state, fixed neighbors, outcome, cue/end marker; explain cause by mechanism, not camera/title/whole-image.
6. **Look and continuity:** recognizable form, material distinctness, purposeful setting, depth planes, consistent light/shadows/scale, one focal subject; 2D material via line weight/shading/silhouette, not photographic texture; no decoration.
7. **Fallback:** preserve objective/causal sequence; without rig use movable cross-section layers, without solver use labelled schematic boundaries/arrows/particles, else record Limitation; never a still, zoom or whole-image move as mechanism.

Guidance lives in selected representation, lighting and adaptive-hybrid modules plus supplements; combinations are guidance, not mandatory dependencies. Optional recommendation names engine/combination and supplied capability, never forcing an uninstalled tool. Detail: `references/materials-and-textures.md`, `references/lighting-and-rendering.md`, supplements; geometry in selected module. Unavailable material/light/style: Limitation and fallback.

## 10. Asset acquisition and reuse principles

Search the catalogue for a recognizable, detailed, licensed object before requesting creation; prefer detailed textured assets over recreation. Check identity, silhouette, proportions, defining parts, material and required movement; convenient but inaccurate assets do not match. If the approved library has the object, use that detailed asset in every scene showing it, described closely enough to match, not a simpler substitute. Request identifying geometry, materials, finish and movement; reuse one requirement and continuity key with the same words for shape, colour, material and size.

Do not name asset files/IDs unless host allows/provides references; host resolves its library. Never fabricate source, licence, credit or asset; keep host-required credits. Do not download, install or generate media unless asked. If nothing fits and creation is supported, request full object/environment description; else use closest supported representation and record Limitation. Reuse unless the object changes state.

### Spoken output and helpers

- Spoken output: reuse final WAV for alignment/mux, verify duration/word timings against script, check intelligibility by listening or accepted speech check. ASR word times are estimates, never forced alignment.

Offline helpers (local Python permitted): `scripts/plan_validator.py --input plan.json --output report.json` checks 15 fields, cue/end, reference and checkpoint contract; `scripts/motion_math.py --input motion.json --output result.json` checks 2D endpoints, interpolation, pivots, fixed parts, sequence and signs (see `scripts/README.md`). They check structure/arithmetic only, not truth or rendered quality; without execution apply rules manually and do not claim they ran.
