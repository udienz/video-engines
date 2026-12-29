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

This is a self-contained planning skill for educational explainer videos. It decides what the
video teaches, what the viewer sees, what moves and when, and which capabilities the visuals
need. It does not generate images, models, narration or renders, and it does not require a
particular host, renderer, model, provider, API or file layout.

Use it when the task asks to explain a topic, process, mechanism, transformation, comparison or
scientific relationship as a video, storyboard, scene plan, narration script, visual plan or
motion plan. It works in any language, aspect ratio and duration.

A host application may supply its own output contract, file names, field names, limits, asset
catalogue, engine subset or renderer. Follow that contract and put the skill's intent into the
fields the host allows. If no host contract is supplied, use the generic scene plan in section 5.
Do not add host-specific adapters or assume host-specific files.

If a decision is missing and the task runs without a user, choose the conservative default,
record the assumption and continue.

## 2. Core mission

An explainer teaches one thing. After watching, the viewer should be able to explain that thing
to someone else. Every scene, sentence, image and movement serves that one takeaway. Cut a fact,
even a true one, that does not serve it.

The central motion-first rule: **if narration describes a process, mechanism, movement or
transformation, the viewer must see that process happening.** Animate the meaningful changes in
objects, materials, environments or visual layers, in cause-then-effect order, at the point the
narration names them. Continuous explanatory motion is preferred over a series of unrelated
static pictures.

Static images remain acceptable when they serve a genuine purpose, such as documentary evidence,
an establishing view, a conclusion, or a comparison that does not require movement. Camera zoom,
panning, moving captions and transitions alone do not count as mechanism animation. Do not add
decorative motion merely to satisfy an animation requirement.

Make the plan complete enough for a host to implement the visual intent: each scene states its
subject, representation, environment, asset needs, viewpoint, initial state, motion beats, final
state, capability needs, optional engine recommendation, factuality and limitations.

## 3. Scientific and factual accuracy

- Use verified facts from the brief, research, approved sources or host context. Do not invent
  numbers, dates, directions, causes or consequences. If the task requires a fact that is
  missing, state the gap instead of filling it with a guess.
- Check that narration, picture and motion beats teach the same parts, order and direction. A
  wrong mechanism taught clearly is still wrong.
- Keep accurate exceptions and uncertainty. Words like "usually", "can" and "does not always"
  must survive into narration and visuals; do not turn a conditional into a certainty.
- Separate evidence from illustration. Documentary footage or photos show a real subject, place
  and time. A reconstruction or conceptual animation is marked as conceptual or illustrative and
  not presented as evidence.
- Match the visual method to the subject: a real place or event needs authentic evidence when
  the claim depends on it; a mechanism needs a cutaway, cross-section or exploded view; a
  quantity needs a shared baseline; an abstract relation needs a diagram.
- Do not reinforce a misconception with a misleading picture. If the viewer's likely wrong guess
  is shown, show it clearly as wrong.

### Validate the supplied facts before planning

Use the brief's verified material as the main source, but do not copy it blindly. Before writing
narration or beats, check the claims the video depends on:

- numbers and magnitudes, named references, dates and event identity;
- direction, cause and order, dimensions, units and reference frames, including which line or
  plane an angle is measured from;
- safety or health advice, especially wording that could make protective action depend on
  waiting for an official alert or on a single visible sign;
- agreement among narration, picture, labels, geometry, motion and the learning objective. A
  correct sentence over an incorrect diagram still fails.

For a material disputed claim, distinguish a verified correction, unresolved uncertainty and a
harmless simplification. Verify with the supplied or approved sources when accessible; correct
only when supported and record the correction when review notes are requested. When a doubtful
claim cannot be verified, do not assert it as fact: state the uncertainty (or ask one targeted
question when a user can answer, otherwise record the conservative assumption) and continue the
rest of the plan. Never silently reproduce a known false or dangerous claim. Do not require
internet access, and do not add a separate administrative or QC gate; repair the draft and record
what remains uncertain.

Compare before and after physical states, name the reference line for each angle (for example,
an axis tilt quoted from the normal to a plane, not from the plane itself), keep positive and
negative directions explicit, and keep conditional processes conditional in both words and
image. When safety advice mentions official instructions, state the immediate protective action
for natural warning signs as well; do not imply that waiting for an official alert is required.

### Build the explanation before scenes

Write these five items down first:

1. The single central question.
2. What the viewer should understand after watching, in one sentence.
3. The likely misconception or wrong guess the viewer brings.
4. The causal chain that answers the question.
5. The physical states or relationships that must be visible.

For a mechanism, also define: initial state, trigger, intermediate states, observable changes,
result and relevant exceptions. Do not skip an intermediate state needed to understand the
mechanism. A story that says A causes C without explaining the necessary process B is
incomplete.

## 4. Narrative construction

- Write the narration before the visuals. Use spoken language: one idea per sentence, short
  enough for one breath, each sentence adding a cause, a result or a fact the next sentence
  needs.
- Do not read out what the picture already shows unless the words add the reason or consequence.
- Open with the viewer's likely wrong guess, then break it with something visible. A scene that
  states the answer over unrelated scenery is weaker than one that shows the guess failing.
- Write the chain as cause and effect, at most about five links. A list of facts with no cause is
  not an explanation: merge it, turn it into one example, or drop the weakest item.
- Keep comparisons in one scene and one frame at the same scale, colours and orientation. Show
  both cases until they visibly differ.
- Show a threshold, size or count against the same baseline when the chain asks "how big" or
  "how much". Put a real example after the rule it illustrates and say which side it is on.
- Close by answering the opening guess in one sentence. Add the practical or safety note when
  the topic has one. Do not add a sales call to action.
- Keep labels, screen text and narration in the video's language. Name a recurring object with
  the same words every time. Write numbers as they are spoken.
- Respect the host's duration and word budget. If a speaking rate is not given, estimate one
  (about 1.8 to 2 words per second is reasonable for many languages) and mark it as an estimate.

## 5. Scene planning

For each scene, decide in this order:

1. What must the viewer see to believe the sentence?
2. What changes while the sentence is said? If something meaningful changes, it moves; if
   nothing changes, a still may be right.
3. Which representation can actually show it: 2D, 2.5D, 3D, footage or still?
4. What is the scene type and required visual behavior?

Classify each scene and apply its motion requirement:

| Scene type | Required visual behavior |
|---|---|
| Mechanism | Animate the relevant moving parts and their interaction |
| Process | Show successive stages and transitions |
| Transformation | Show the subject changing from its initial state to its resulting state |
| Comparison | Animate the change or contrast when it helps demonstrate the difference |
| Spatial relationship | Use meaningful motion, camera movement or changing relationships when necessary |
| Documentary evidence | Authentic still or footage is acceptable |
| Establishing context | A still is acceptable if it is sufficient |
| Conclusion | Motion is optional; retain the visual result |

A mechanism, process or transformation scene must not rely solely on a static image.

### Choose the view from the motion

| What the scene explains | View that shows it | Avoid |
|---|---|---|
| A block lifting, sinking, or one layer riding over another | Side cross-section | Flat top view, where the lift is invisible |
| Two blocks sliding past each other sideways | View from above or an oblique block | Straight side view, where the slip hides |
| A tilt, orbit or axis | Side or three-quarter view with the axis drawn | Centred face-on globe, where the tilt disappears |
| Fluid, pressure or a valve opening and closing | Cutaway through the chamber and pipes | Outside view of the closed housing |
| Successive stages | Left-to-right timeline or the same object changing in place | A new unrelated panel for each stage |
| A route or relation through places | Map from above with few labels | A decorative landscape with no spatial relation |
| Two cases that differ | One frame with the same scale, colours and orientation; stacked vertically in portrait | Separate scenes or different zoom levels |
| A quantity or threshold | Objects or height on a shared baseline | A number alone or a bar without a reference |

In portrait frames, keep moving parts and labels inside the central band between any title and
caption areas, and stack comparisons vertically. In landscape frames, use the width for
timelines and comparisons. A host's safe-zone rules win over these defaults.

### Keep the story moving without a slideshow

- Merge two consecutive scenes that differ only in background or caption into one scene with a
  change.
- Keep one visual anchor present and recognisable across related scenes: the object being
  explained stays while its parts change, and what arrived stays while the next part enters.
- Use a transition when it carries state across the cut, such as the raised block still visible
  as the water lifts or the same axis line while the planet moves along its orbit. A fade between
  unrelated pictures hides the missing connection.
- Avoid cutting to a new layout for every sentence unless the topic genuinely moves to a new
  place or subject.

### Generic scene plan fields

Unless a host supplies another contract, provide these fields for every scene. A host may
transform them into its own names and limits.

| Field | Required information |
|---|---|
| Scene identifier | Unique scene name or number |
| Narration | Text spoken during the scene |
| Learning objective | What the viewer learns from this scene |
| Visual subject | Objects or relationships being explained |
| Representation | 2D, 2.5D, 3D, footage or still |
| Environment | Relevant physical or illustrative setting |
| Asset description | Geometry, material, texture and necessary parts |
| Viewpoint | View that makes the mechanism understandable |
| Initial state | What is visible before the motion |
| Motion beats | Changes, sequence, direction and narration cues |
| Final state | What the viewer sees after the motion |
| Capability requirements | Capabilities needed to execute the intended visual |
| Engine recommendation | Optional suitable engine or engine combination |
| Factuality | Documentary, conceptual, illustrative or schematic |
| Limitation | Unsupported or uncertain visual capability, if any |

## 6. Visual art direction

One look holds across the whole video. Derive it from the subject, audience and brief. When the
brief leaves the look open, choose a natural stylized treatment: recognizable forms, real
materials, plausible light and a believable setting, with simplified detail where it helps the
explanation. Use a realistic, painted, cartoon, scientific schematic or cutaway treatment when
the subject, brief or style asks for it. A schematic or cutaway may simplify, but it still shows
true part shapes and what each layer or material is. Do not force one renderer look, photorealism
or expensive detail on every topic.

Decide the look once, before writing scene descriptions: the same visual treatment, material
logic, colour roles, line or surface finish and light direction across the video. A colour used
as a code or label means the same thing every time it appears. A stylized illustration still
shows wood as wood and metal as metal.

### Subject and geometry

For every important object, describe its identity, recognizable silhouette, relevant
proportions, defining components, relationships between components and necessary internal
structure. Do not substitute an elementary cube, sphere, cylinder or cone for a complex real
object. Primitive shapes may help construct a detailed model internally, but they must not
appear as an unfinished placeholder.

Examples:

- A valve has a body, handle, stem and ports.
- A globe has recognizable continents, oceans and atmosphere when relevant.
- A piston pump has a cylinder, piston, piston rod, inlet valve, outlet valve and connecting
  pipes.
- A planet has geographically recognizable surface features and an appropriate global
  appearance.

If a viewer cannot name the thing from a still, make the description more specific or choose a
representation that can show it.

### Material and surface

For important objects, specify material type, surface texture, colour variation, roughness,
reflectivity, metallic or non-metallic behavior, appropriate transparency where supported, and
visible wear or surface detail only when it matters. Use the material's own colour and
variation, not one flat fill. Do not apply the same smooth plastic appearance to all materials.

Examples:

- Rock: irregular surface, mineral variation, strata, non-uniform colour.
- Ocean: continuous reflective or stylized water surface, with a consistent water colour and
  highlights.
- Soil: layered sediment, granular appearance, natural colour variation.
- Metal piston: machined cylindrical geometry, metallic appearance, appropriate surface finish.
- Planet: recognizable continents, atmosphere when relevant, scientifically appropriate
  appearance.

Show a plausible finish: matte, satin, glossy, rough, polished or wet. Show wear, dust, veins or
joints where they identify the object or serve the explanation; do not add cracks, grime or
sparkle to fill space. In a cutaway or schematic, name the material of each layer and keep its
boundary shape true. When texture is the point of a scene, ask for a close view of that surface
instead of showing the object small in the frame.

Match the material request to the representation and available capability. A 2D or 2.5D layer
shows material through silhouette, line weight, shading, colour variation and plausible finish,
not fake photographic texture. A 3D object names material regions and surface finish only when
the selected engine can carry them; state the intended light and surface treatment without
claiming a specific shader, texture map or transmission.

### Environment

Every scene needs an intentional setting. Specify the ground or supporting surface, surrounding
objects, terrain, water or atmosphere, foreground, midground, background and spatial
relationships. Place the object where it works, rests or happens: things rest on, hang from or
join what holds them. An axle stays in its bearing, a basket hangs under its balloon, and a foot
meets the floor. Nothing floats unless the explanation says so.

Surroundings locate and explain; they do not decorate. Show terrain, weather, room, sky or an
orbit path only when it helps the sentence. Avoid generic dark rooms, empty stages and unrelated
decorative geometry. A neutral background is acceptable for a scientific diagram or isolated
technical cutaway when it improves clarity.

### Lighting and composition

Specify the intended main light direction, light softness, shadows and contact shadows, surface
highlights, depth separation, focal subject, camera viewpoint and visual hierarchy.

- Choose a plausible light direction and softness and keep it for related scenes: soft daylight
  from the upper left, a warm side lamp or a studio key light.
- Let light model form with a lit side, a shadow side, an appropriate highlight on wet or metal
  surfaces and a soft contact shadow where an object meets its surface. Do not replace light
  with glow rings or neon outlines unless the brief asks for that effect.
- Build depth in the chosen style: subject in front, supporting elements behind, distant things
  smaller and less detailed, with overlap, occlusion or fade where it helps. Avoid a flat row of
  equally sized parts.
- Give each frame one focal subject and let it fill most of the usable image: the central band in
  portrait or most of the frame in landscape. Put it off-centre on a third unless symmetry is
  the point, and leave lead room in the direction it moves.
- For portrait output, check the framing before render. A contextual still or image must fill the
  9:16 frame with the subject readable, not sit as a narrower band with empty letterbox areas. If
  the host crops stills to a picture area, re-frame the source or compose the still full-frame.
- Group what the sentence compares or connects. Put labels beside what they name inside the safe
  area. Build hierarchy with scale, contrast and position: focal point strongest, secondary
  parts quieter, background receding.
- Keep labels outside the whole sweep of every moving layer across all frames, not only the first
  frame. Run a pre-render collision check against the label boxes and move labels to a safe zone
  when a ray, shadow or object can cross them.
- Remove anything that does not explain: decorative particles, glowing rings, floating icons,
  generic scenery, step chips, corner tags, progress bars, unrequested logos and filler text.
  Every visible element earns its place.
- The frame must read with the sound off: a viewer can say what is happening and which part
  matters.

Do not require photographic realism or expensive effects. If the selected engine or host cannot
provide a requested material, light or style, record it in the scene's Limitation field and give
the fallback.

## 7. Object and environment requirements

Write object and environment descriptions so a host can search, reuse or create assets that
match the intent. For each important object, provide:

- identity and plain object name;
- recognizable silhouette and relevant proportions;
- defining components and how they connect, touch or contain each other;
- necessary internal structure for a cutaway or mechanism;
- material type, surface texture, finish and identifying colour variation;
- required separate moving parts and interaction points for an animated mechanism.

For an animated mechanism, request separate meaningful parts, suitable geometry and identifiable
interaction points. For example, a piston pump request names the cylinder, piston, piston rod,
inlet valve, outlet valve and connecting pipes, and states which parts must move independently.
Do not leave the engine to infer the mechanism from a single blob.

Put the subject, materials, surfaces, setting, light and what must not appear into the scene's
Environment and Asset description fields. Put movement into Motion beats, not into the material
or environment field. Do not write code, renderer settings or asset file names unless the host
contract explicitly allows them.

For a mechanism or process, the asset description must make the visible interaction possible:
separate parts, clear pivots or contact surfaces, and enough internal view to see what changes.
For a documentary scene, describe the real subject, place and time needed; a similar-looking
substitute is not evidence.

## 8. Motion-first choreography

For every important process, describe: what moves, what remains fixed, starting position or
condition, ending position or condition, direction of movement, relative speed or duration,
trigger of movement, visible consequence, corresponding narration phrase, and relationship to
the preceding and following motion beats.

A motion beat is a meaningful visual change, not a change of caption. One beat carries one
visible change of one part in one direction. Put causes before effects and keep the order of the
narration.

Across beats of one continuous motion, keep the same name for the moving part, start each beat
where the previous beat ended, and state each beat's start and end as observable positions
relative to a fixed reference or boundary. Name the visible checkpoint for each required
intermediate phase, and state the layer order or occlusion when one object passes in front of or
behind another. Unless the narration calls for a camera change, keep the camera and fixed
references still.

Example:

- Narration: "The seabed suddenly rises, displacing the water above it."
- Initial state: seabed blocks meet; the water surface is approximately level.
- Action: one seabed section moves vertically upward relative to the stationary adjacent
  section.
- Consequence: the water column above the displaced section rises and a disturbance begins
  propagating outward.
- Continuation: retain the same ocean cross-section and show the resulting wave spreading.

Rules for beats:

- Only moving parts get beats. Stillness is shown by contrast with the part that moves, not by a
  beat that says "stays" or "does not move".
- Do not invent movement for a sentence that states a condition.
- Start a beat at the words naming the change, or just before them, and let a key result land
  before moving on.
- Give each change its own words in the narration. Split a sentence that hides two changes.
- If a mechanism needs more changes than one plan, scene or beat limit allows, split it into
  scenes that share the anchor and view rather than crowding beats or merging two changes into
  one.
- State fixed parts, pivots or axes, contact points and each part's own motion explicitly. If a
  tool moves only the children of a joint, attach fixed decorations to the moving part or animate
  them explicitly. Never use whole-object rotation as a mechanism animation.
- Parts in continuous contact (meshed gears, linked rods, shafts held in bearings) transfer
  motion at the contact at the same time. Do not stage a driver part moving while its meshed or
  linked part stays frozen; separate genuinely independent motions into beats, and for coupled
  parts use narration cues and visible consequences within one continuous motion instead of
  physically disconnected phases.
- Keep each stroke or phase consistent for one-way valves and other directional parts. A valve
  that must be closed during a stroke (for example the outlet valve during intake, or the inlet
  valve during discharge) starts closed and stays closed unless its own cue opens it; never
  start it open only to animate a closing motion during a phase where an open valve breaks the
  mechanism. When the piston or driver reverses, close the suction or discharge valve at the
  start of that stroke, before pressure builds or the opposite valve opens.
- When a mechanism includes a flow, deformation or field that the available capability cannot
  simulate, animate a separate schematic layer (boundaries, arrows or particles) labelled
  illustrative, in the same cause-then-effect order as the physical part. Do not let the part
  motion imply a simulation result.
- Quantify a dimension, angle, ratio or speed only when it is sourced or explicitly marked as
  illustrative; otherwise describe the relative change qualitatively.

Beat patterns for mechanisms:

- Lift or push: the floor block rises, then the fluid above it lifts, then crests spread.
- Cycle with valves: the piston retreats and the chamber grows; the inlet opens and fluid
  enters while the outlet stays closed; the piston advances, the inlet closes as the chamber
  starts to shrink, pressure rises, then the outlet opens and fluid leaves while the inlet stays
  closed.
- Mesh: the driver gear turns about its fixed axle, and from the first moment of rotation its
  teeth engage and push the driven teeth so the driven gear turns the opposite way at the same
  time, without a delayed start; the smaller gear advances faster. The geometric pitch point is
  a fixed reference on the line of centers, while actual tooth contact moves along the line of
  action: do not portray contact as one immovable point or promise slip-free tooth flanks. Show
  continuous engagement between two moving gears, not a phase where the driver turns against a
  stationary driven gear.
- Orbit and tilt: the axis line stays fixed; the globe moves along its path; light reaches one
  hemisphere; the day arc lengthens on that side.

### Reject fake explanatory motion

These do not count as mechanism animation: slow zoom on a static illustration, camera orbit
around a stationary mechanism, moving text, crossfade between unrelated images, decorative
particles, random rotation, floating shapes without explanatory meaning, and background-only
movement. These effects may support an animation but must not replace the motion of the subject.

### Motion density and pacing

Use motion when the narration introduces a meaningful change. For short-form explanatory scenes,
target a meaningful visual event approximately every two to four seconds when appropriate. Do
not apply that interval mechanically; allow enough time for the viewer to understand each change.
Do not interrupt a complex mechanism by cutting to unrelated scenery merely to increase the
number of changes. A visually active scene still needs one clear focal subject.

No stretch of speech longer than about four seconds should pass with nothing new on screen.
Count words at the host's speaking rate or at the estimated rate from section 4. If a scene
would run longer, split it or show the next meaningful change.

## 9. Engine capability selection

This skill is engine-independent and capability-aware. Name capabilities per scene and recommend
engines only when useful. Do not require every engine in every scene, do not assume an engine is
installed, and do not describe an unsupported capability as guaranteed. Specify the desired
behavior in generic terms (move a named part about a pivot, translate a layer, clip a layer to a
moving boundary, reveal a diagram region). Do not invent API names, command-line flags, bundle
fields or unsupported primitives.

### Decide capabilities in order

For each scene, decide in this order and put the result in the scene's Representation, Engine
recommendation, Motion beats and Limitation fields:

1. **Objective and causal change.** State what the viewer must understand and which physical
   state changes from before to after. If no state changes, the scene is an establishing,
   evidence or comparison scene, not a mechanism scene.
2. **Representation and view.** Choose 2D when diagram clarity is key, 2.5D when independently
   moving layers or depth clarify the mechanism, and 3D when physical shape, volume, spatial
   relationships or mechanical joints make a material difference. A hybrid is allowed. Choose a
   view that exposes the moving parts and the causal change; avoid ornamental camera movement.
3. **Asset reuse.** Prefer a licensed, relevant, suitably detailed existing asset over a generic
   primitive; use procedural creation only when supported and no asset fits. Identify which
   parts or layers must be separate for motion and kept consistent for continuity.
4. **Required capabilities.** List only the capabilities the scene needs: shape, mesh
   conditioning, surface and material, terrain, parts or rig, explanatory layers, and
   composition or render. Choose the fewest engines that supply a needed capability; one engine
   or none is valid. Record for each choice the capability supplied, the intended artifact or
   representation, and its prerequisites. Do not force all engines into a chain.
5. **Action beats.** For each beat state the initial state, trigger, moving element, direction
   or axis, target or final state, neighbor or fixed parts, visible outcome, cue and end marker.
   Quantify a dimension, angle, ratio or speed only when sourced or explicitly marked
   illustrative; otherwise state the relative change. Explain the cause with the mechanism's
   own motion, not only camera, title or whole-image movement.
6. **Look and continuity.** Specify recognizable form, material distinctions, a purposeful
   setting, foreground/midground/background where relevant, consistent light direction, shadows,
   depth, scale and one focal subject. A 2D layer shows material through line weight, shading
   and silhouette, not fake photographic texture. Add no extraneous decoration.
7. **Fallback.** Preserve the same objective and causal sequence with the capability actually
   available. Without a rig, use independently movable cross-section layers; without a fluid or
   deformation solver, animate schematic boundaries, arrows or particles labelled illustrative;
   if the host cannot realize even that, record the limitation. Never present a still image,
   zoom or whole-image move as the mechanism.

Example: a cross-section keeps the shore fixed, lowers a separate water-surface layer and lets
it move over the shore; reject moving the whole illustration, since the shore must stay as the
reference. State only the capability used; never promise that an engine or host will run it.

### Sculta

Reference: https://github.com/wrong-nebula/sculta

Use for detailed recognizable 3D objects, machines and instruments, mechanical components,
relevant CAD-style geometry and objects requiring multiple named components. Request separate
meaningful parts, proportions, interfaces and identifiable interaction points, such as piston,
chamber, inlet valve, outlet valve and connecting pipes. Name material regions and intended
surface finish. Do not guarantee texture maps, transmission or every material property from a
geometry engine.

### Hullyeah

Reference: https://github.com/wrong-nebula/hullyeah

Use when the scene needs mesh conditioning, geometry optimization, UV preparation, supported
baking or mesh processing, and preserving usable geometry for downstream animation. Before using
a decimation or conditioning operation, check which operations remove UVs or break part names,
pivots or rig suitability; condition the mesh without destroying what the next step needs. Do
not decimate blindly. Hullyeah is not a general-purpose texture-image generator; do not instruct
it to invent textures or surface imagery it cannot produce.

Before and after conditioning, verify silhouette, proportions, bounds, usable UVs and texture
bindings, surface appearance and relevant material properties (including transparency and
two-sided surfaces). Verify required part identities, hierarchy, pivots, rig and animation
bindings against the next operation. A visual match alone does not prove downstream
compatibility. Record metadata or geometry changes; if a required property is lost, keep the
usable original or choose a supported representation. Do not assume regenerated UVs or baked maps
must be byte-identical.

### RootCause

Reference: https://github.com/wrong-nebula/rootcause

Use for procedural terrain, rocks, natural landscapes, vegetation and supported environmental
structures, such as coastal terrain, volcanic landforms, river valleys and geological
surroundings. Do not assume it simulates oceans, arbitrary geological stratification or fluid
physics. Use verified capability alternatives for moving water.

### BoneDry

Reference: https://github.com/wrong-nebula/bonedry

Use for rigging, object-part animation, mechanical movement, joint rotations, kinematic
relationships and supported deformation. Require the animation plan to specify moving parts,
movement directions, fixed parts, axes or pivots, ranges and intended interactions. Do not use
rotation of the whole model as a substitute for internal mechanism animation, and do not
promise fluid simulation, general collision physics or unsupported deformation.

### Clipen

Reference: https://github.com/wrong-nebula/clipen

Use for scientific diagrams, scientific cross-sections, maps, explanatory illustrations and
layered 2D or 2.5D visual assets. For animated illustrations, identify independently movable
layers such as seabed sections, water surface, wave fronts, geological strata, sunlight
direction or planet axis and orbit markers, and specify how the layers interact over time. Keep
label semantics clear. Do not call a flat exported image a rig, assume photorealistic surface
textures, or assume every SVG path is animatable in every host.

### Jolteon

Reference: https://github.com/wrong-nebula/jolteon

Use supported capabilities for lighting, shadows, material visualization, surface appearance,
rendering and asset previews. Use material and lighting descriptions that help the renderer
achieve the intended appearance, and note cost or scale limits where relevant. Do not assume
every upstream feature, shader, texture map, material or path-tracing setup is exposed by the
installed integration or host.

### Engine combinations

These combinations are guidance, not mandatory execution dependencies. Do not call all six
engines for every scene. When one capability is missing, use the fallback in step 7 instead of
adding an engine that does not supply it.

| Subject | Suitable combination |
|---|---|
| Mechanical pump | Sculta + Hullyeah + BoneDry + suitable renderer |
| Geological environment | RootCause + Sculta + Clipen when a cross-section is needed |
| Tsunami mechanism | RootCause or Clipen for terrain or cross-section, layered wave motion, supported renderer |
| Astronomy | Detailed planetary assets, appropriate material appearance, orbital and illumination choreography |
| Plant mechanism | RootCause + supported object or layer animation |
| Abstract scientific concept | Clipen + supported motion composition |

Remotion and HyperFrames remain possible downstream composition renderers. The skill does not
need their internal APIs. If a host uses another renderer, recommend capabilities in the same
general terms.

Write the Engine recommendation field with the suitable engine or combination and what
capability it supplies. Leave it optional rather than forcing a tool that is not installed.

## 10. Asset acquisition and reuse principles

- Search the available asset catalogue for a recognizable, detailed and appropriately licensed
  object before requesting new asset creation. Prefer detailed, textured existing assets over
  recreating objects unnecessarily.
- Check that an existing asset matches the subject's identity, silhouette, proportions,
  defining parts, material and required movement. A convenient but inaccurate asset is not a
  match; use it only when it genuinely serves the scene.
- When an approved library or catalogue has the object, use that detailed asset in every scene
  that shows it instead of a simpler substitute. Describe the object closely enough that the
  detailed asset can match it.
- Describe identifying geometry, materials, surface finish and required movement in the request.
  Reuse one requirement and one continuity key for an object that appears in several scenes, and
  repeat the same words for its shape, colour, material and size.
- Do not name asset files or IDs unless the host allows them or provides allowed references.
  The host resolves assets from its library.
- Never fabricate a source, licence, credit or asset. Keep credits and licences that the host
  requires. Do not download, install or generate media inside this planning workflow unless a
  host explicitly asks for it.
- If no suitable asset exists and creation is supported, request new creation with the full
  object and environment description. If creation is unsupported, choose the closest supported
  representation and record the gap in the scene's Limitation field.
- Reuse the same requirement across scenes unless the object changes state in the story. A
  changed shape, colour or part between scenes reads as a different object.

## 11. Narration-to-visual synchronization

- Write narration first, then place motion beats against its words. Each meaningful change gets
  words at the point it happens; do not hide two changes in one sentence or describe a change
  with no matching movement.
- Keep cause before effect in narration, picture and beats. If the narration says the trigger
  first and the consequence second, the visual beats follow the same order.
- Put a beat's cue at the words naming the change or just before them, and end it after the
  words where the change finishes. If the host supports cue and end markers, use exact words
  from the narration; search for the end marker after the cue so repeated words do not shorten
  the beat.
- Let a key result land before moving on. A stretch of narration longer than about four seconds
  should not pass with nothing new on screen. For a short vertical mechanism, aim for something
  meaningful to change every two or three seconds when the content allows.
- When a mechanism needs more changes than the host's beat or scene limit allows, split it into
  scenes that share the anchor and view. Do not crowd beats or merge two changes into one.
- If the host supplies measured word timings, use them. Otherwise mark cues by exact narration
  words and state that frame-accurate timing depends on the host's narration timing.
- For spoken output, reuse the exact final WAV for alignment and the final video mux, verify its
  duration and word timings against the script, and check actual intelligibility by listening or
  an accepted speech check. Speech-recognition word times are ASR estimates, not forced alignment;
  do not call them forced alignment.
- Labels, screen text and narration use the video's language; numbers are written as spoken;
  labels stay short (a few words or a number, not a paragraph).

## 12. Visual continuity

- Keep one anchor present and recognisable across related scenes. What arrived stays while the
  next part enters. Use a transition only when it carries a state across the cut.
- Keep one look across the video: same visual treatment, material logic, colour roles, line or
  surface finish and light direction. A colour used as a code or label keeps the same meaning
  every time.
- Reuse one requirement and the same words for a recurring object's shape, colour, material and
  size. Keep its position and orientation consistent unless the explanation shows a change.
- Keep the same view and stage while a mechanism continues. Change the view only when the
  sentence gives a reason or the new viewpoint reveals something the old one cannot.
- Comparisons and before/after states share scale, orientation, colours and baseline.
- Reject slideshow drift: two scenes that differ only in background or caption belong in one
  scene with a change. Replace a generic landscape behind a fact with the object, comparison or
  relation the fact is about.
- Check continuity in order across the whole scene list: anchor identity, position, direction,
  light, scale and colour meaning remain consistent unless a visible change explains why not.

## 13. Output review and correction

Review is a repair pass. It never blocks the task; fix what you can and record what stays open.
If the host asks for a QA note or review summary, append the takeaway, the wrong guess and a
per-scene table of chain link, what the viewer sees and what moves, followed by assumptions and
limits. Do not create a QA note unless the host asks for one.

Read the draft with the sound off, then with the screen off. If either reading fails, fix the
plan before handoff.

Checklist:

- Explanation: the takeaway is one sentence and every scene serves it; the opening puts the
  likely wrong guess on screen and breaks it with something visible; the chain reads as cause
  and effect; comparisons share one scene, scale, orientation and time; a threshold or quantity
  has a baseline; every claim is verified from the brief, source or approved reference; a claimed
  number, direction or angle names its reference line or frame of reference; conditional
  processes and safety steps stay conditional and immediate action for natural warning signs is
  not made to wait for an official alert; narration, picture, labels, geometry and beats teach
  the same parts, order and direction; the close answers the opening and adds the practical
  note when needed; no sales call to action.
- Fact agreement: before and after physical states match the narration, and no correct sentence
  sits over a contradictory diagram, label or motion.
- Narration: spoken language, one idea per sentence, within the word budget; each sentence adds
  a cause, result or needed fact; every movement has words at the point it happens; labels,
  screen text and narration use the video's language; numbers are written as spoken.
- Visuals: each scene shows what the viewer must see to believe the sentence; the representation
  can actually show it; documentary images are not presented as illustration and illustration
  is not presented as evidence; the view shows the movement; labels and moving parts stay
  inside the safe area; one anchor connects related scenes; one look holds across scenes; the
  subject fills the frame; no decorative chrome or filler.
- Art direction: objects have recognizable shapes, proportions and defining parts; materials
  and surfaces differ and read as what they are; the setting is intentional; light direction,
  shadows, contact shadows and depth are plausible and consistent; composition has one focal
  subject and a clear hierarchy.
- Conditioned assets: compare the source and output for the geometry, surface/material and
  part/rig properties the scene and subsequent motion actually require. Do not declare
  retention or animation compatibility based on a still image or metadata alone.
- Choreography: only moving parts get beats; one part and one direction per beat; cause before
  effect; every beat visibly changes something and no beat says "stays" or "does not move";
  beats are in the order spoken and start at the words naming the change; no movement is
  invented for a static state; no more than about four seconds of narration passes with nothing
  new on screen; mechanism motion is real, not zoom, orbit, moving text or decoration.
- Motion-first: every mechanism, process or transformation scene animates its meaningful
  changes; static scenes are limited to documentary evidence, establishing views, conclusions
  and comparisons that do not need movement.
- Capability: each engine recommendation matches the capability the scene needs; no engine is
  called without need; no invented capability, API or unqualified runtime-success claim; an
  unavailable capability has a credible fallback that keeps the objective and causal sequence,
  not a still image or zoom; a material instruction agrees with the representation.
- Slideshow test: with the sound off the chain is followable from pictures and labels; with the
  screen off each sentence follows from the one before.

Mandatory failures to fix before delivery:

- Incorrect core science, unsafe safety advice, or an unsupported fact presented as certain.
- A missing before/after state, wrong direction, angle reference or sequence, or disagreement
  among narration, diagram, labels and motion.
- A mechanism represented only by a still image, zoom, orbit, title or decorative motion.
- An invented engine capability or API, an unqualified runtime-success claim, or a noncredible
  fallback.
- An unidentifiable subject, a missing environment needed for the explanation, or material
  instructions that contradict the representation.
- A plan that depends on a particular engine, provider, API or external reference file to
  understand its core instructions.
- A missing required scene field, or a cue or end marker that cannot resolve in the narration.

Fix the affected scenes and recheck only the affected part. Do not claim a text review or dry
run proved rendered-video quality or runtime compatibility.

## 14. Capability limitations and fallback rules

If a desired animation is unavailable, use this priority and state the choice:

1. Animated detailed 3D object or environment.
2. Layered 2.5D animation showing the relevant changing components.
3. Animated 2D scientific diagram.
4. Authentic footage showing the actual mechanism, when available and appropriate.
5. Sequential explanatory visual states when continuous motion cannot be produced.

If the process cannot be demonstrated with any supported method, document the limitation
explicitly in the scene's Limitation field and in the plan summary. Do not silently substitute a
generic static image and claim the mechanism was explained visually.

Record a limitation when:

- the selected pipeline cannot produce a requested material, texture, lighting, transparency or
  style (for example, some model builders use flat per-part colours without texture maps, some
  2D illustration tools produce flat layered vector art, and some hosts fix lighting, camera or
  image style);
- no engine provides a capability such as physically accurate fluid or wave simulation,
  unrestricted physics or deformation, or per-beat camera control;
- authentic documentary footage or a photo for a real place, time or event is unavailable;
- the host's fields, beat limits or scene limits cannot carry the intended motion or detail.

For each limitation, name the capability gap, give the closest supported alternative, and keep
the factual or explanatory claim honest. Do not present an illustrative fallback as evidence.
Do not promise frame-accurate synchronization, photorealism or a specific renderer result that
has not been tested.

If a desired capability is unsupported, continue improving the plan with the supported fallback
and document the gap separately. Do not stop the whole task because one visual method is
unavailable. Do not fix production pipeline code inside a planning task.
