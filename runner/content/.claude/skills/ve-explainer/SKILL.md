---
name: ve-explainer
description: >
  Plan a motion-first educational explainer video: explanation, narration,
  scene plan, art direction, object requirements, choreography, continuity and
  review. Use when asked to explain a concept, process, mechanism or
  transformation as a video, storyboard, narration script or animation plan.
  Follow a host contract when one is supplied.
user-invocable: true
---

# VE Explainer

## Studio mode

When `.studio/task.json` exists, the host contract is `templates/studio-files.md` plus the task prompt, and this mode applies: read this file once, then only the route references of the chosen style. Skip the 15-field list, the QA-note wording, offline helpers and the asset and engine checklists in `references/standalone.md`. Every rule of sections 2-8 and 11-14 stays in force.

## 1. Skill description and activation conditions

Motion-first explainer planner for any topic, language, ratio or duration; it generates no media and assumes no host, renderer, provider, API or layout.

Host contract (fields, limits, catalogue, engines, renderer) wins; map intent into it. With an unreachable user choose a conservative default, record it and continue.

### Package loading and conditional routing

Read each selected reference once before scene planning; load no unselected module.

Modules: `references/2d.md` (2D scene or layer), `2.5d.md` (moving depth layers), `3d.md` (3D object, volume, terrain, rig, mechanism), `adaptive-hybrid.md` (mixed representations or engines), `motion-and-animation.md` (any motion), `materials-and-textures.md` (identity, material, finish), `lighting-and-rendering.md` (light, shadow, composition, render); supplements for 3D, 2.5D or hybrid only: `motion-3d.md`, `materials-3d-optics.md`, `lighting-3d-optics.md`.

Pure 2D loads `SKILL.md` and the four common references (2d, motion, materials, lighting). A missing or unreadable module means a corrupt package: stop and report. If optional scripts cannot run, apply section 13 by hand and say no automated check ran.

## 2. Core mission

An explainer teaches one thing the viewer can later explain; cut true facts that do not serve it. **Motion-first rule:** narration about process, mechanism, movement or transformation must show it happening through meaningful object/material/environment/layer change in cause-then-effect order; explanatory motion beats unrelated stills. Stills fit documentary evidence, establishing views, conclusions or motionless comparisons. Zoom, pan, captions and transitions alone are not mechanism animation; no decorative motion.

## 3. Scientific and factual accuracy

- Verified facts only (brief, approved sources, host context); never invent numbers, dates, directions, causes or consequences; state a fact gap rather than guess. Narration, picture and beats teach the same parts, order and direction; a wrong mechanism fails.
- Keep uncertainty ("usually", "can", "does not always") in words and visuals; never make a conditional certain. Separate documentary evidence from labelled conceptual or illustrative reconstruction; show the likely wrong guess as wrong.
- Check before narration and beats: numbers, magnitudes, dates, identities, direction, cause, order, dimensions, units, frames and each angle's reference line or plane. Safety and health advice must not delay action until an official alert or one visible sign. Narration, image, labels, geometry, motion and objective agree.
- Disputed claims: separate verified correction, uncertainty and harmless simplification; verify through approved sources when reachable and correct only what they support. If unverifiable, state the uncertainty (or a conservative assumption); never assert a false or dangerous claim as fact. Repair the draft and record what stays uncertain.
- Compare before/after; state positive/negative direction; keep conditional processes conditional. Safety advice also gives the immediate protective action for natural warning signs.
- Before scenes define central question, one-sentence takeaway, likely misconception, causal chain and physical states; a mechanism also needs initial state, trigger, intermediates, observable changes, result and exceptions; never skip a needed intermediate (A causing C without B is incomplete).

## 4. Narrative construction

- Narration first, spoken: one idea per sentence, each adding cause, result or a needed fact; don't narrate what the picture shows unless adding a reason or consequence.
- Open with the likely wrong guess and break it visibly; never put the answer over unrelated scenery. Keep the cause-effect chain to about five links; merge, use one example, drop the weakest.
- Comparisons share frame, scale, colours and orientation until visibly different; threshold/size/count uses one baseline; a real example follows the rule and says which side it shows.
- Close by answering the opening guess in one sentence; add a practical or safety note if relevant; no sales CTA. Labels, screen text and narration use the video's language; recurring names stay consistent; numbers read as spoken; labels short. Respect the duration and word budget; without a rate assume 1.8-2 words/second and mark it an estimate.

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

Mechanism, process or transformation must not rely solely on a static image. Real places and events use authentic evidence; mechanisms use a cutaway, cross-section or exploded view.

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

Choose the picture for the sentence's claim, not the topic's scenery. A scene that explains a mechanism, a quantity or a comparison uses a labelled drawing (visual type `vector`, with `choreography` where it moves) that draws that sentence's claim; never an `ai_image` scenery picture of the topic, and never an `ai_image` whose description says no text, no labels or no arrows. A `photo` must match the scene's subject and setting: a desert-mirage scene needs a photo that shows a desert or road mirage, chosen by the source description, not the file name.

Portrait: keep moving parts and labels in the central band between title and caption areas; stack comparisons vertically. Landscape: use width for timelines and comparisons; host safe-zone rules win. Merge consecutive scenes differing only in background or caption into one scene with a change. Transitions only when state crosses the cut; a fade between unrelated pictures hides a missing connection. No new layout per sentence unless the topic moves place or subject.

In a Studio task the host's file shapes replace the 15-field list; outside a host contract use the list in `references/standalone.md`.

## 6. Visual art direction

One look across the video from subject, audience and brief; if open, a natural stylized treatment with recognizable forms, real materials, plausible light and a believable setting. A schematic or cutaway keeps true part shapes and layer identity; no forced photorealism. Decide once: treatment, material logic, colour roles, line finish and light direction. Describe objects by identity, silhouette, proportions, defining components and needed internal structure; never substitute a cube, sphere, cylinder or cone for a complex real object (primitives may build it internally, never appear as a placeholder). If a viewer cannot name it from a still, be specific or choose a representation that shows it.

## 7. Object and environment requirements

- Describe objects and environments for search, reuse or creation: plain name, recognizable silhouette and proportions, defining components and how they connect, internal structure for a cutaway or mechanism, material, surface, finish and identifying colour, and the separate moving parts with their interaction points. A piston pump names cylinder, piston, rod, inlet and outlet valves, pipes and which move independently; never let an engine infer a mechanism from one blob.
- Put subject, materials, surfaces, setting, light and forbidden elements in Environment or Asset description and movement in Motion beats; no code, renderer settings or asset filenames unless the host allows.
- Mechanism and process assets need clear pivots, contact surfaces and an internal view. A documentary scene names the real subject, place and time; a similar substitute is not evidence.

## 8. Motion-first choreography

Per process state moving/fixed parts, start/end state, direction, relative speed/duration, trigger, visible consequence, narration phrase and adjacent beat. One beat = one visible change of one part in one direction, not a caption change; cause precedes effect and narration order holds. Continuous motion keeps part names, starts where the previous beat ended, uses a fixed reference, shows intermediate checkpoints and states layer order and occlusion; keep camera and fixed references still unless narration calls for change.

Only moving parts get beats; no "stays"/"does not move" beat and no invented motion for a condition. Cue at change words or just before; key results land; each change gets its own words; split sentences hiding two changes. Beyond host limits split scenes sharing anchor/view. State fixed parts, pivots/axes and contacts; never whole-object rotation as mechanism motion. Continuous-contact parts move together; one-way/directional parts stay consistent per stroke (a valve that must close starts closed unless its cue opens it). If flow, deformation or a field cannot be simulated, animate a separate labelled illustrative layer and do not imply simulation. Quantify only when sourced or marked illustrative.

Fake motion (zoom, orbit around a stationary mechanism, text, crossfade, decoration, background movement) never replaces subject motion. Short-form scenes: a meaningful event about every 2-4 s, one focal subject, no gap over ~4 s. Beat patterns and examples: `references/motion-and-animation.md` (3D: `motion-3d.md`); timing: section 11.

## 9. Engine capability selection

Name capabilities per scene; never assume an engine is installed, promise an unsupported capability or invent an API, flag or field. Pick the representation (2D diagram clarity, 2.5D independent layers, 3D shape and joints, hybrid allowed) and a view that exposes the moving parts. The fallback keeps the causal sequence: movable cross-section layers without a rig, labelled schematic arrows or particles without a solver, else a recorded Limitation; never a still, zoom or whole-image move as mechanism. The full checklist is in `references/standalone.md`.

## 10. Asset acquisition and reuse principles

Search the catalogue for a recognizable, detailed, licensed object before requesting creation; if the approved library has the object, use that asset in every scene showing it, described closely enough to match, never a simpler substitute. Never fabricate a source, licence, credit or asset; keep host-required credits; reuse one requirement and the same words for a recurring object unless it changes state. Details: `references/standalone.md`.

## 11. Narration-to-visual synchronization

- Narration first; place beats on its words: each meaningful change gets words where it happens, no two changes in one sentence and no described change without matching movement; cause precedes effect.
- Cue at the words naming the change or just before; end after the words where it finishes. Host cue and end markers use exact narration words, with the end found after the cue so repeated words do not shorten a beat.
- Let key results land; no stretch over ~4 s without something new. Beyond host limits split scenes sharing anchor and view; never crowd beats or merge changes.
- Use supplied measured word timings; else mark cues by exact words and say frame-accurate timing depends on the host's narration timing. Word times from speech recognition are estimates.

## 12. Visual continuity

Keep one anchor present across related scenes: the explained object stays while parts change, what arrived stays while the next enters, and transitions carry state across cuts. Keep one look (treatment, material logic, colour roles, line finish, light direction); colour codes and labels keep their meaning. Reuse the same words for a recurring shape, colour, material and size; position and orientation stay consistent unless a visible change explains them. Keep the view while a mechanism continues; change it only when narration gives a reason. Comparisons and before/after share scale, orientation, colours and baseline. Reject slideshow drift: replace a generic landscape behind a fact with the object, comparison or relation. Check in order: anchor, position, direction, light, scale, colour meaning.

## 13. Output review and correction

Review repairs; it never blocks. Fix what you can and record open issues. Write a QA note only if the host asks. Read the plan sound-off, then screen-off, and fix failures before handoff. Check sections 3-12, above all: true science and safe advice, honest evidence labels, a view that exposes the motion, real mechanism motion (not zoom, orbit, text or decoration), one change per beat in cause-then-effect order, exact cue and end words, no unexplained gap over ~4 s, and each scene proving its sentence.

Mandatory failures: wrong core science, unsafe advice or an unsupported fact stated as certain; a missing before/after state, wrong direction, angle reference or sequence, or narration, diagram, label and motion that disagree; a mechanism shown only by still, zoom, orbit, title or decoration; an invented capability or API, or a fallback that is not credible; an unidentifiable subject, missing environment or contradictory material; a core rule tied to one engine, provider or external file; a missing scene field or unresolvable cue or end marker. Fix the affected scenes and recheck them. A text review never proves rendered quality or runtime compatibility.

## 14. Capability limitations and fallback rules

If the animation wanted is unavailable, choose in this order: detailed 3D object, layered 2.5D, animated 2D diagram, authentic mechanism footage, sequential visual states. If nothing shows the process, record a Limitation and a summary; a static image is never called a mechanism explained.

Record a Limitation when a requested material, texture, lighting, transparency or style is missing; accurate fluid or wave simulation, free physics or per-beat camera control is absent; documentary footage or a photo is unavailable; or host limits cannot carry the motion or detail. Name the gap and the closest honest alternative; never present an illustration as evidence or promise frame-accurate sync, photorealism or untested renderer results. Keep the fallback when one capability fails; do not stop the task or fix pipeline code.

Offline helpers (`scripts/plan_validator.py`, `scripts/motion_math.py`) are described in `references/standalone.md`; they check structure and arithmetic only, and you never claim they ran when they did not.
