# 3D lighting, occlusion and optical effects

## Scope

3D/2.5D/hybrid occlusion, contact and soft shadows, and the optical effect ledger covering subsurface scattering, planar reflection, volumetric lighting, emissive materials and bloom.

## When to read

Once before planning scenes when a 3D, 2.5D or hybrid plan specifies occlusion, shadows, optical effects or emissive/bloom appearance. Pure 2D uses `references/lighting-and-rendering.md` only.

## Supported techniques

## Occlusion and shadow rules

Keep geometry, camera and light constant when comparing an occlusion or shadow control.

### Ambient and contact occlusion

- Intent: darken cavities and contact areas so form and grounding read correctly.
- Trigger: object rests on support, parts overlap, cavities are deep or detail is dense.
- Generic inputs: method (baked occlusion map, path-traced/screen-space shading or painted 2D
  cue), map slot/channel packing, strength/radius/scale, ground plane and contact point, main
  light direction and softness.
- Support predicate: separate generation/binding from sampling. Hullyeah `bake_maps` can generate
  and bind an occlusion texture (V1.5 output added one), but binding is not proof the renderer
  samples it. Real contact shadow needs a grounded render with visible support, fixed light and
  camera, and measured darkening at contact versus adjacent lit surface. V1.8ground-R strict
  512 spp baseline shows a local contact shadow under the sandstone on a cyclorama (center strip
  luminance minimum 61.63 vs side mean 134.95; 27.84% of strip pixels below 0.85x side mean);
  the dark-stage art arm contact shadow is telemetry-only. Jolteon path tracing also produces
  geometric occlusion when geometry, camera and light are correctly set.
- Fallback: paint or layer a soft contact shadow in 2D/2.5D, use lit/shadow-side shading plus an
  explicit support/contact cue, and record an unverified occlusion map as a limit.

### Soft shadows

- Intent: show light size/softness and ground the subject with a penumbra.
- Trigger: key/area/environment light matters to form, setting or grounding.
- Generic inputs: light type, size or angular diameter, direction/azimuth/elevation, intensity or
  exposure, ground/receiver surface, expected shadow softness, contact geometry.
- Support predicate: the renderer exposes area/angular/environment light and a verified path
  (path tracing or equivalent) that produces soft edges; verify shadow on a receiver at constant
  geometry/camera/light. A black blob or prompt keyword does not prove soft shadow. Checked:
  V1.8ground-R baseline strict PASS through Jolteon's direct CLI route; `engines.render` uses
  fixed path tracing at 24 spp with the `studio_soft` environment, which is not an isolated
  soft-shadow test. Do not extend these claims to other routes.
- Fallback: soft translucent/contact-shadow shapes in 2D/2.5D, shaped shading, or a hard shadow
  labelled schematic; do not promise volumetric lighting or a specific renderer outcome.

## Optical effect ledger

Each effect separates instruction, host contract, engine/source, render and runtime proof. A
capability exists only on the exact checked route; another CLI flag or upstream engine feature is
not host support.

| Effect | Checked status | Evidence boundary | Required fallback |
|---|---|---|---|
| Subsurface scattering / diffuse transmission | **NOT SUPPORTED ON CHECKED PATH**; **NOT TESTED** | No SSS input in wrapper or scene material; host model contract rejects glTF `extensions`; Jolteon CLI `trans` is not exposed | Diffuse colour variation or illustrated light transmission; no SSS claim |
| Planar reflection | **NOT SUPPORTED ON CHECKED PATH**; **NOT TESTED** | No planar mirror geometry, reflection probe, SSR or blur control in wrapper/worker path; highlight or environment map is not planar reflection | Highlight, matte reflection cue or labelled schematic; no mirror claim |
| Volumetric lighting | **NOT SUPPORTED ON CHECKED PATH**; **NOT TESTED** | Fixed wrapper passes no fog/medium inputs; worker scenes define no medium density or attenuation; Jolteon CLI fog is upstream only | Labelled schematic rays/beam with flat gradient; no physical scattering claim |
| Self-emission material | **RENDER PROOF** on one paired cube still | Core glTF `emissiveFactor` consumed by `engines.render`; `KHR_materials_emissive_strength` rejected by host model contract | Use only core emission with measured gain; no arbitrary intensity extension |
| Post-process bloom / halo | **NOT SUPPORTED ON CHECKED PATH**; **NOT TESTED** | No bloom/composer pass in worker scene-3d or wrapper; paired emission still shows no added halo pixels | Matte surface, painted highlight or labelled graphic; no halo/glow claim |
| Emissive contribution to scene lights | **NOT TESTED** | No light-probe or emitter-illumination test; no host contract guarantees emission lights other objects | Add explicit key/fill light or schematic light cue; no casting-light promise |

### Subsurface scattering and light transmission

- Intent: light passes through skin, wax, leaf, jade or liquid and softens inside the volume.
- Trigger: material meaning depends on transmitted/softened light rather than surface colour.
- Generic inputs: material region, transmission colour/amount, thickness or path length,
  scattering radius/colour, refractive index, light source and receiving surface.
- Support predicate: host accepts and passes transmission/scattering parameters to the engine,
  and a paired opaque/transmissive render at fixed geometry, camera and light shows the expected
  internal glow or transmitted light. Scalar opacity or alpha cutout is not SSS or refraction;
  neither is a brighter diffuse colour. Checked path: glTF `extensions` is rejected (including
  transmission/volume extensions), scene materials expose only basic colour/opacity, and the fixed
  wrapper has no transmission input.
- Limit: no physically accurate translucency, refraction or thickness claim from an unverified
  material tag or alpha channel.
- Fallback: diffuse colour variation, painted/illustrated light transmission (lighter core and
  warmer thin edge) or cutaway shading. Label it illustrative; never call it SSS.

### Planar reflection

- Intent: a flat mirror-like floor, water plane or glass reflects real scene geometry with
  geometry-correct position and optional roughness blur.
- Trigger: explanation needs the reflected image of a specific object or a real mirror surface.
- Generic inputs: reflecting plane geometry and orientation, reflected scene/objects, camera,
  resolution, roughness/blur or Fresnel falloff, clipping plane.
- Support predicate: renderer renders reflected real geometry across a planar surface (mirror
  pass/probe or equivalent), and a paired camera/geometry test shows the reflected silhouette
  moving consistently with the real object; glossy roughness must visibly blur it. An
  environment map or specular highlight is lighting, not a reflection of scene geometry.
- Limit: screen-space or environment highlights, painted streaks or a darkened floor do not
  prove planar reflection; no mirror claim without a matched test.
- Fallback: matte surface plus explicit highlight, stylised reflection-shaped colour block, or
  labelled schematic; never claim physically reflected geometry.

### Volumetric lighting

- Intent: visible light volume in haze, dust, fog or a shaft, with density/attenuation controlling
  brightness and falloff.
- Trigger: atmosphere or a light beam is part of the explanation.
- Generic inputs: participating medium bounds, density/extinction, albedo/colour, anisotropy,
  light source shape/direction/intensity, background and camera.
- Support predicate: host passes medium density and attenuation to the renderer and a paired
  density/lighting test shows a visible volume that responds to those values and occludes/glows
  consistently with scene depth. Generic fog, flat translucent cone, gradient overlay or
  prompt keyword is not physical volume scattering.
- Limit: checked wrapper/scene contract has no medium density or attenuation input; upstream CLI
  fog is not exposed. A schematic ray cone is illustrative only and never a physical simulation.
- Fallback: labelled schematic light rays/beam, soft flat gradient cone or 2D glow shape kept
  distinct from geometry; label schematic and promise no scattering physics.

### Emissive material and bloom

- Intent: self-emission is a surface that sends its own colour/brightness; bloom is an optional
  post-process halo around bright pixels, and light casting is a separate illumination effect.
- Trigger: indicator, lamp, screen, hot metal or glowing object must read as emitting; bloom or
  scene lighting only when explicitly needed and supported.
- Generic inputs: emissive colour/strength, emissive texture/mask, receiving surface for cast
  light; for bloom: threshold, radius, intensity, dirt/lens response; fixed exposure and camera
  for comparison.
- Support predicate: (1) self-emission: paired control/treatment identical except core glTF
  `emissiveFactor` shows same mask/bbox with higher foreground luminance and colour shift toward
  the emission colour; (2) scene-light contribution: paired emitter-on/off with a separate
  receiving surface shows measured illumination change beyond the emitter itself; (3) bloom:
  host exposes a post-process pass and a paired threshold/intensity test shows a halo outside the
  source silhouette. Source platform, shader keyword or raised brightness alone proves none of
  the other two.
- Checked proof: V2.1.4 paired 12-triangle cube stills via `engines.render` at 512x512
  transparent, 24 spp fixed path; mask/bbox identical, foreground mean Rec.709 luminance
  160.687 -> 186.074 (gain 1.158), mean `R-B` 6.460 -> 44.354 (+37.894). This proves core
  `emissiveFactor` is consumed on that route. `KHR_materials_emissive_strength` fails host model
  validation before render; wrapper/scene path has no bloom pass, and the paired still adds no
  halo pixels. Bloom, decorative glow and cast-light behavior remain unsupported/untested.
- Limit: no decorative glow, overexposure or neon rings; do not promise lighting other objects
  or a halo without the separate predicate. Emission strength extension is not host-supported.
- Fallback: core emissive surface only where measured, otherwise a bright flat colour plus
  explicit label/highlight; omit bloom, use a painted highlight if a graphic cue is needed, and
  add an explicit light for cast illumination without claiming self-emission caused it.

## Steps

1. Fix geometry, camera and light before comparing any occlusion or shadow control.
2. State the effect, host contract, engine/source, render proof and fallback separately for every optical claim.
3. Treat a capability as present only on the exact checked route; another CLI flag or upstream feature is not host support.
4. Use only measured emission or proven lighting; never present decorative glow as evidence.
5. Record unsupported effects in Limitation and use the listed supported fallback.

## Failure and fallback

Unsupported or unproven effects stay limitations. If an occlusion, shadow or optical effect is unsupported, keep the explanation with painted or layered contact shadows, soft shaped shading, explicit highlights, labelled schematic rays or a separate explicit light. Never promise photorealism, physical scattering, mirror reflection, bloom or untested renderer results.
