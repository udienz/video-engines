# Materials and textures

## Scope

Material identity and surface description for important 2D/common objects: recognizability, material regions, finish and limits.

## When to read

Before planning when objects need material identity, finish or texture; skip when none is described. For 3D/2.5D/hybrid surfaces (displacement, procedural textures, alpha masking, optical materials) read `references/materials-3d-optics.md`.

## Supported techniques

Describe identity, recognizable silhouette, proportions, defining components, relationships and internal structure; if a viewer cannot name the object from a still, be specific or choose a representation that shows it. Specify material type, surface texture, colour variation, roughness, reflectivity, metallic/non-metallic behavior, transparency where supported, and visible wear only where it matters. Use the material's own colour variation, not one flat fill; show plausible finish (matte, satin, glossy, rough, polished, wet), with wear/dust/veins/joints only to identify or explain. In cutaways name each layer's material and true boundary; request a close view when texture is the point. Match recognizable rock, water, soil, metal and planet surface character.

## Unsupported or unproven on this path

A 2D/2.5D layer shows material via silhouette, line weight, shading, colour variation and finish, not fake photographic texture. A 3D object names material regions and finish only when the engine carries them; state intended light/treatment without claiming a shader, map or transmission. Do not assume procedural/image texture, displacement, alpha cutout, double-sided rendering, subsurface scattering or planar reflection unless the host reports it. Checked path: alpha `MASK` and glTF `emissiveFactor` have render proof; other optical status is in `references/materials-3d-optics.md` and `references/lighting-3d-optics.md`.

## Steps

Fix look once (treatment, material logic, colour roles, finish, recurring-colour meaning). Name each object's material regions, finish, colour variation and identifying detail without decorative grime/sparkle; keep each cutaway layer's material and true boundary. Match request to representation/capability; put unsupported gaps in Limitation with a fallback.

## Failure and fallback

When texture, transparency, metallic response or a shader is unavailable, use the closest honest cue (colour variation, shading, silhouette, opaque fill) and record Limitation. Never claim a property the representation cannot carry or hide missing logic with flat fill or decorative noise.
