---
name: ve-explainer
description: >
  Plan a motion-first educational explainer video: scientific explanation,
  narration, scene plan, visual art direction, object and environment
  requirements, choreography, engine capability selection, continuity and
  review. Use when asked to explain a concept, process, mechanism or
  transformation as a video, storyboard, narration script or animation plan
  for any topic, language, aspect ratio or duration. Works with any host;
  follow a host contract when one is supplied.
user-invocable: true
---

# VE Explainer

## 1. Skill description and activation conditions

Motion-first explainer planner for lesson, visuals, meaningful motion and capabilities; generates no media, assumes no host, renderer, provider, API or layout. Covers any topic, process, mechanism, transformation, comparison or scientific relation, language, ratio or duration; outputs video, storyboard or scene/narration/visual/motion plan.

Host contract (fields, limits, catalogue, engines, renderer) wins; map intent into it, else use section 5 generic plan. No assumed adapters/files; with an unreachable user choose a conservative default, record it and continue.

### Package loading and conditional routing

Read `SKILL.md` always; read each selected reference once before scene planning, not per scene. Resolve paths one hop from the skill directory; never load unselected modules.

| Select module | When needed |
|---|---|
| `references/2d.md` | 2D scene or layer |
| `references/2.5d.md` | 2.5D or moving depth layers |
| `references/3d.md` | 3D object, volume, terrain, rig or mechanism |
| `references/adaptive-hybrid.md` | Multiple representations, hybrid or mixed engines |
| `references/motion-and-animation.md` | Subject, material, environment or layer motion |
| `references/materials-and-textures.md` | Object identity, material or finish |
| `references/lighting-and-rendering.md` | Lighting, shadows, composition, setting or render |
| `references/motion-3d.md` | 3D/2.5D/hybrid motion or organic templates |
| `references/materials-3d-optics.md` | 3D/2.5D/hybrid materials or surface/optics |
| `references/lighting-3d-optics.md` | 3D/2.5D/hybrid lighting or optical effects |

Pure 2D loads only `SKILL.md` and the four common route references (`references/2d.md`, motion, materials, lighting); `-3d`/`-optics` supplements load only for 3D, 2.5D, hybrid/multi-representation plans or explicit detail need. Missing, unreadable or escaping module means corrupt package: stop and report, no silent fallback. If optional scripts/tests cannot run, apply section 13 manually and state no automated check ran; never fake execution.

## 2. Core mission

An explainer teaches one thing the viewer can later explain; cut true facts that do not serve it. **Motion-first rule:** narration about process, mechanism, movement or transformation must show it happening through meaningful object/material/environment/layer change in cause-then-effect order; explanatory motion beats unrelated stills. Stills fit documentary evidence, establishing views, conclusions or motionless comparisons. Zoom, pan, captions and transitions alone are not mechanism animation; no decorative motion. Each scene binds subject, representation, environment, assets, view, start/end states, beats, capabilities, optional engine, factuality and limits.

## 3. Scientific and factual accuracy

- Verified facts only (brief, approved sources, host context); never invent numbers, dates, directions, causes or consequences; state a fact gap rather than guess. Narration, picture and beats teach the same parts, order and direction; a wrong mechanism fails.
- Keep uncertainty ("usually", "can", "does not always") in words and visuals; never make a conditional certain. Separate documentary evidence from labelled conceptual or illustrative reconstruction; show the likely wrong guess as wrong.
- Use authentic evidence for real places/events; cutaway, cross-section or exploded view for mechanisms; shared baseline for quantity; diagram for abstract relation.
- Check facts before narration/beats: numbers, magnitudes, dates, identities, direction, cause, order, dimensions, units, frames and each angle's reference line/plane. Safety/health advice must not delay action until an official alert or one visible sign. Narration, image, labels, geometry, motion and objective must agree.
- Disputed claims: separate verified correction, uncertainty and harmless simplification; verify via approved sources if accessible, correct only when supported, record corrections if requested. If unverifiable, state uncertainty (one targeted question if possible, else conservative assumption); never assert false or dangerous claims as fact. No internet/admin/QC gate; repair the draft and record remaining uncertainty.
- Compare before/after; name each angle's reference line (e.g. tilt from plane normal, not the plane); state positive/negative direction; keep conditional processes conditional. Official-instruction safety advice must also give immediate protective action for natural warning signs; never imply waiting for an official alert.
- Before scenes define central question, one-sentence takeaway, likely misconception, causal chain and physical states; a mechanism also needs initial state, trigger, intermediates, observable changes, result and exceptions; never skip a needed intermediate (A causing C without B is incomplete).

## 4. Narrative construction

- Narration first in spoken language: one idea per sentence, one breath, each adding cause, result or needed fact; don't narrate what the picture already shows unless adding reason or consequence.
- Open with the likely wrong guess and break it visibly; never put the answer over unrelated scenery. Keep the cause-effect chain to about five links; merge, use one example, drop the weakest.
- Comparisons share frame, scale, colours and orientation until visibly different; threshold/size/count uses one baseline; a real example follows the rule and says which side it shows.
- Close by answering the opening guess in one sentence; add practical/safety note if relevant; no sales CTA. Use video language for labels, screen text and narration; recurring names stay consistent; numbers read as spoken; labels short. Respect duration/word budget; without a rate estimate assume 1.8-2 words/second and mark it an estimate.

## 5. Scene planning

Per scene decide: what must the viewer see to believe the sentence; what changes while it is said (meaningful change moves, else a still may be right); representation (2D, 2.5D, 3D, footage, still); scene type and behavior.

| Scene type | Required visual behavior |
|---|---|
| Mechanism | Animate parts and interaction |
| Process | Stages and transitions |
| Transformation | Initial -> result change |
| Comparison | Animate the difference |
| Spatial relationship | Motion/camera/relation changes when needed |
| Documentary evidence | Authentic still/footage |
| Establishing context | Still if sufficient |
| Conclusion | Motion optional; keep result |

Mechanism, process or transformation must not rely solely on a static image.

| Explains | View that shows it | Avoid |
|---|---|---|
| Lifting, sinking, layer riding another | Side cross-section | Flat top view hiding lift |
| Sideways sliding | Above or oblique block | Straight side hiding slip |
| Tilt, orbit, axis | Side/three-quarter view, axis drawn | Face-on globe hiding tilt |
| Fluid, pressure, valve cycle | Cutaway through chamber and pipes | Closed housing exterior |
| Successive stages | Left-to-right timeline or same object changing in place | Unrelated panel per stage |
| Route through places | Map from above, few labels | Decorative landscape |
| Differing cases | One frame, same scale/colours/orientation; vertical stack in portrait | Separate scenes or different zoom |
| Quantity/threshold | Objects or height on shared baseline | Number alone or unreferenced bar |

Portrait: keep moving parts and labels in the central band between title/caption areas; stack comparisons vertically. Landscape: use width for timelines/comparisons; host safe-zone rules win. Merge consecutive scenes differing only in background or caption into one scene with change. Keep one anchor present and recognizable: the explained object stays while parts change; what arrived stays while the next enters. Transitions only when state crosses the cut; a fade between unrelated pictures hides a missing connection. Avoid a new layout per sentence unless the topic moves place or subject.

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

## 6. Visual art direction

One look across the video from subject, audience and brief; if open, natural stylized treatment with recognizable forms, real materials, plausible light, believable setting, simplified where helpful. Schematic/cutaway keeps true part shapes and layer/material identity; no forced photorealism or expensive detail. Decide once: treatment, material logic, colour roles, line/surface finish and light direction; colour codes/labels keep meaning. Describe objects by identity, recognizable silhouette, proportions, defining components, relationships and needed internal structure; never substitute cube/sphere/cylinder/cone for a complex real object (primitives may build internally, never appear as placeholder). If a viewer cannot name it from a still, be specific or choose a representation that shows it.

## 7. Object and environment requirements

- Describe objects/environments for search, reuse or creation: identity/plain name; recognizable silhouette/proportions; defining components and how they connect/touch/contain; internal structure for cutaway/mechanism; material type, surface texture, finish, identifying colour variation; separate moving parts and interaction points.
- Request separate meaningful parts, geometry and identifiable interaction points: a piston pump names cylinder, piston, rod, inlet/outlet valves, pipes and which move independently; never let an engine infer a mechanism from one blob.
- Put subject, materials, surfaces, setting, light and forbidden elements in Environment/Asset description; movement in Motion beats. No code, renderer settings or asset filenames unless host allows.
- Mechanism/process assets need clear pivots/contact surfaces and internal view to see change. Documentary scenes describe real subject/place/time; a similar substitute is not evidence.

## 8. Motion-first choreography

Per process state moving/fixed parts, start/end state, direction, relative speed/duration, trigger, visible consequence, narration phrase and adjacent beat. One beat = one visible change of one part in one direction, not a caption change; cause precedes effect and narration order holds. Continuous motion keeps part names, starts where previous beat ended, uses a fixed reference, names intermediate checkpoints visibly, states layer order/occlusion; keep camera/fixed references still unless narration calls for change.

Only moving parts get beats; no "stays"/"does not move" beat and no invented motion for a condition. Cue at change words or just before; key results land; each change gets its own words; split sentences hiding two changes. Beyond host limits split scenes sharing anchor/view. State fixed parts, pivots/axes and contacts; never whole-object rotation as mechanism motion. Continuous-contact parts move together; one-way/directional parts stay consistent per stroke (a valve that must close starts closed unless its cue opens it). If flow/deformation/field cannot be simulated, animate a separate labelled illustrative layer without implying simulation. Quantify only when sourced or marked illustrative.

Fake motion (zoom, orbit around stationary mechanism, text, crossfade, decoration, background movement) never replaces subject motion. Short-form scenes: meaningful event about every 2-4 s when appropriate; one focal subject; no gap over ~4 s. Full rules, beat patterns and examples: `references/motion-and-animation.md`; 3D/2.5D/hybrid: `references/motion-3d.md`; cue/end timing: section 11.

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

## 11. Narration-to-visual synchronization

- Narration first; place beats on its words: each meaningful change gets words where it happens; no two changes in one sentence and no described change without matching movement. Cause precedes effect.
- Cue at words naming the change or just before; end after words where it finishes. Host cue/end markers use exact narration words; find end after cue so repeated words do not shorten a beat.
- Let key results land; no stretch over ~4 s without something new; short vertical mechanisms change meaningfully every 2-3 s when content allows.
- Beyond host limits split scenes sharing anchor/view; never crowd beats or merge changes. Use supplied measured word timings; else mark cues by exact words and state frame-accurate timing depends on host narration timing.
- Spoken output: reuse final WAV for alignment/mux, verify duration/word timings against script, check intelligibility by listening or accepted speech check. ASR word times are estimates, never forced alignment.

## 12. Visual continuity

Keep one anchor present across related scenes: explained object stays while parts change; what arrived stays while next enters; transitions carry state across cuts. Keep one look: treatment, material logic, colour roles, line/surface finish, light direction; colour codes/labels keep meaning. Reuse one requirement and same words for recurring shape, colour, material, size; position/orientation stay consistent unless visible change explains. Keep view/stage while mechanism continues; change view only when narration gives a reason or reveals what old view cannot. Comparisons and before/after share scale, orientation, colours and baseline. Reject slideshow drift: scenes differing only in background/caption become one scene with change; replace generic landscape behind a fact with the object, comparison or relation. Check continuity in order: anchor, position, direction, light, scale and colour meaning.

## 13. Output review and correction

Review repairs; never blocks. Fix what you can and record open issues. QA note only if host asks: takeaway, wrong guess, per-scene chain link, visible action, assumptions, limits. Read sound-off then screen-off; fix failures before handoff.

Verify sections 3-12: scientific/factual/safety/angle rules, honest evidence labels, representation-appropriate material, view exposing motion, composition/hierarchy, one anchor/look, safe labels outside motion, real mechanism motion (not zoom/orbit/text/decoration), one change per beat in cause-then-effect order, exact cue/end words, no unexplained gaps over ~4 s, routed modules, minimal engine fit, credible fallback, each scene proving its sentence, sound-off chain and screen-off sentences.

Mandatory failures: wrong core science, unsafe advice or unsupported fact as certain; missing before/after state, wrong direction/angle reference/sequence, or narration-diagram-label-motion disagreement; mechanism only by still/zoom/orbit/title/decoration; invented capability/API, unqualified runtime claim or noncredible fallback; unidentifiable subject, missing environment or contradictory material; core rule tied to one engine/provider/API/external file; missing scene field or unresolvable cue/end marker. Fix affected scenes; recheck them. Text review or dry run never proves rendered quality or runtime compatibility.

## 14. Capability limitations and fallback rules

Unavailable animation: choose and state priority: detailed 3D object/environment; layered 2.5D; animated 2D diagram; authentic mechanism footage; sequential visual states. If nothing shows the process, record Limitation and summary; never call a static image mechanism explained.

Record Limitation when requested material, texture, lighting, transparency or style is missing (flat colours/vector art, fixed host look); accurate fluid/wave simulation, unrestricted physics/deformation or per-beat camera control is absent; documentary footage/photo is unavailable; or host field/beat/scene limits cannot carry the motion/detail. Name the gap and closest supported honest alternative; never present illustration as evidence or promise frame-accurate sync, photorealism or untested renderer results. Keep fallback when one capability fails; do not stop the task or fix pipeline code.

Offline helpers (local Python permitted): `scripts/plan_validator.py --input plan.json --output report.json` checks 15 fields, cue/end, reference and checkpoint contract; `scripts/motion_math.py --input motion.json --output result.json` checks 2D endpoints, interpolation, pivots, fixed parts, sequence and signs (see `scripts/README.md`). They check structure/arithmetic only, not truth or rendered quality; without execution apply rules manually and do not claim they ran.
