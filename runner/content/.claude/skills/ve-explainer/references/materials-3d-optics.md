# 3D materials and optical material techniques

## Scope

3D surface detail and optical material techniques for 3D, 2.5D and hybrid plans: displacement, procedural textures, alpha masking, self-emission, subsurface scattering, transmission, reflection and bloom limits.

## When to read

Once before planning scenes when a 3D, 2.5D or hybrid plan needs surface relief, texture sampling, alpha cutout or optical material behavior. Pure 2D uses `references/materials-and-textures.md` only.

## Supported techniques

## Surface technique rules

Use a surface technique only when material identity, relief or silhouette depends on it. State
technique, physical meaning, scale and support predicate in Capability requirements; name each
material region and finish once. Do not add decorative grime, noise or glow.

### Displacement

- Intent: change real outline, height or contact geometry, not only shading.
- Trigger: erosion, strata, carved/embossed profile or another visible silhouette/bound change.
- Generic inputs: height/pattern source, physical amplitude in metres, feature wavelength or
  repeat scale, mapping/UV or projection axis, mesh resolution/detail density, seed if procedural.
- Support predicate: the engine or host changes vertex positions and the output shows a measured
  height, bound or silhouette change. A normal or bump map changes shading only and does not
  satisfy displacement.
- Fallback: real geometry relief (procedural rock/terrain or sculpted mesh), or honest surface
  shading labelled as normal shading. Never promise shader displacement from a normal map alone.

### Procedural textures

- Intent: meaningful colour variation, material regions, roughness/metallic response and detail
  at a stated scale, repeatable when needed.
- Trigger: material identity or explanation depends on surface detail rather than flat colour.
- Generic inputs: material regions, base-colour palette and variation range, roughness/metallic
  ranges, normal/detail scale and strength, tiling/repeat count, seed or version.
- Support predicate: an engine/host produces or supplies a portable texture that the renderer
  actually samples; a material binding or prompt keyword is not proof of sampled response.
- Fallback: distinct material colours, roughness and silhouette cues in any medium; vector
  gradients, freeform paint and blend modes in 2D; a licensed or pre-made textured asset. Hullyeah
  preserves or bakes existing maps and is not a free-form texture generator. RootCause can emit
  bound PBR maps for supported natural assets (albedo, normal, metallic-roughness verified); a
  bound map does not prove isolated normal/roughness sampling. Clipen has vector gradients and
  freeform paint, not photographic or procedural noise maps.

### Alpha masking and transparency

- Intent: cut out a silhouette or open holes (leaf card, mesh, grille), or overlap see-through
  layers.
- Trigger: cutout shape must come from texture alpha rather than geometry, or painted layers
  overlap.
- Generic inputs: alpha source (RGBA base colour or separate mask), mode (`OPAQUE`, `MASK`,
  `BLEND`), cutoff from 0 to 1 (0.5 typical for MASK), `doubleSided` for thin cards, layer order
  and opacity for 2D layers, valid RGB outside the cutout for OPAQUE controls.
- Support predicate: glTF MASK needs an alpha-bearing image bound as baseColorTexture,
  `alphaMode="MASK"` and `alphaCutoff`; verify the rendered alpha shape/cutout, not just the
  material tag. BLEND requires proof of sorting/depth handling; alpha does not prove refraction
  or opacity physics. Checked host path: `engines.render` produced cutout leaf silhouettes with
  MASK cutoff 0.5 and `doubleSided=true` on crossed cards (foreground 25.30% to 6.96%, 72.50%
  relative reduction) while the OPAQUE control showed full rectangles. Clipen emits RGBA PNG
  layers composed with alpha. Hullyeah has a card-thinning foliage path for MASK/BLEND materials
  and conditioning can drop `doubleSided` or rename parts (observed V1.5), so verify flags, UVs,
  maps, names, pivots and bounds after conditioning.
- Fallback: model the cutout as real geometry or separate opaque shapes; for 2D use Clipen layers
  with explicit front/back order. If BLEND sorting is unproven, use MASK or opaque shapes.

## Optical material techniques

Use these only with the support predicate proven on the selected host; source tags and prompt
keywords are not proof. Distinguish surface emission from scene lighting and from post-process
bloom.

### Subsurface scattering and transmission

- Intent: light scatters inside or transmits through a volume (skin, wax, leaf, jade, liquid).
- Trigger: translucency or thickness is part of material identity or explanation.
- Generic inputs: transmission colour/amount, thickness/path length, scattering radius/colour,
  refractive index, light and receiving surface.
- Support predicate: host passes transmission/scattering inputs and a fixed-camera/light paired
  render shows internal softening or transmitted light; alpha opacity/MASK is not refraction or
  SSS. Checked path: **NOT SUPPORTED ON CHECKED PATH** (no material input; glTF `extensions`
  rejected by host model validation).
- Fallback: diffuse/illustrated light transmission with lighter core and warmer thin edge;
  label illustrative and never claim SSS.

### Planar reflection

- Intent: flat mirror, water or glass reflects actual scene geometry, with roughness blur when
  glossy.
- Trigger: reflected object identity or mirror-like surface is part of the explanation.
- Generic inputs: plane geometry/orientation, scene to reflect, camera, resolution, roughness/
  blur, Fresnel/clipping.
- Support predicate: paired camera/geometry test shows the reflected silhouette at the correct
  planar position and roughness blurs it; specular highlight or environment map is not a
  geometry reflection. Checked path: **NOT SUPPORTED ON CHECKED PATH**; no planar probe, SSR or
  mirror pass.
- Fallback: highlight, matte reflection cue or labelled schematic; never claim a mirror reflection.

### Self-emission, bloom and cast light

- Intent: `emissive` surface radiates its own colour; `bloom` adds a post-process halo; cast light
  illuminates other objects.
- Trigger: lamp, screen, indicator or hot object must appear self-lit; halo or illumination only
  when separately needed and supported.
- Generic inputs: emissive colour (core `emissiveFactor`), optional strength/texture, bloom
  threshold/radius/intensity, explicit receiving surface for cast-light checks.
- Support predicate: self-emission needs paired control/treatment with only emission changed and
  measured luminance/colour gain at identical silhouette; cast light needs an emitter-on/off
  receiving-surface change; bloom needs a host post-process pass and a paired halo measurement.
  Checked: core `emissiveFactor` **RENDER PROOF** on one paired cube still (gain 1.158, `R-B`
  +37.894, identical mask); `KHR_materials_emissive_strength` rejected by host validation; bloom
  **NOT SUPPORTED ON CHECKED PATH** (no pass, no added halo pixels); emissive cast light
  **NOT TESTED**.
- Limit: never use decorative glow, overexposure or neon rings, and never promise emission casts
  light or produces bloom without its own proof.
- Fallback: measured core emission or bright flat colour plus label/highlight; explicit separate
  light for illumination; no bloom claim.

## Steps

1. Use a surface or optical technique only when material identity, relief or silhouette depends on it.
2. State technique, physical meaning, scale and support predicate in Capability requirements.
3. Name each material region and finish once; never add decorative grime, noise or glow.
4. Verify host proof for the exact route; treat missing proof as unsupported and record the gap.
5. Choose the closest honest fallback and keep illustrative labels explicit.

## Failure and fallback

Unsupported or unproven surface and optical techniques stay limitations. When displacement, texture sampling, alpha cutout or an optical material response is unavailable, use real geometry relief, honest normal shading, distinct colour/roughness/silhouette cues, opaque geometry, painted highlights or labelled illustrative transmission. Record Limitation; never claim a property the representation cannot carry.
