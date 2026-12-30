# Lighting, environment and rendering

## Scope

Look, setting, light, shadows, depth, composition and renderer appearance for 2D/common scenes, plus Jolteon guidance.

## When to read

Before a scene specifying lighting, shadows, composition, setting or rendered appearance; optional for a pure text plan. For 3D/2.5D/hybrid occlusion, shadows, optical effects and the ledger read `references/lighting-3d-optics.md`.

## Supported techniques

Keep one look: treatment, material logic, colour roles, line/surface finish, light direction; colour codes and labels keep meaning. Every scene needs an intentional setting with ground/support, surroundings, terrain, water/atmosphere and foreground/midground/background spatial relationships. Things rest on, hang from or join what holds them; nothing floats unless the explanation says so. Surroundings locate and explain, not decorate: show terrain, weather, room, sky or orbit path only when it helps the sentence.

Specify light direction, softness, shadows, contact shadows, highlights, depth separation, focal subject, camera viewpoint and hierarchy; keep direction/softness consistent in related scenes. Light models form: lit side, shadow side, highlight on wet/metal, soft contact shadow; no glow rings or neon unless requested. Depth: subject in front, supporting elements behind, distant things smaller/less detailed, with overlap, occlusion or fade; avoid a flat row of equal parts.

One focal subject fills most usable image (central band in portrait, most of frame in landscape), off-centre on a third unless symmetry is the point, with lead room in movement direction. For portrait check framing before render: contextual still/image fills 9:16 with readable subject, not a narrow band with empty letterbox; re-frame if the host crops. Group what the sentence compares/connects; labels sit beside what they name inside safe area; hierarchy comes from scale, contrast and position. Keep labels outside every moving layer's sweep across all frames; run a pre-render collision check and move labels crossed by a ray, shadow or object. Remove decorative or unrequested elements. The frame must read sound-off: viewer can say what happens and which part matters. Record missing material, light or style in Limitation with fallback.

Jolteon: supported lighting, shadows, material visualization and previews; describe intended material/light, note cost/scale limits, assume only host-exposed features, never invent APIs.

## Unsupported or unproven on this path

Volumetric scattering, shader graphs, bloom, planar reflection, subsurface scattering and per-beat light changes are not guaranteed unless the host reports and proves them; prompt keywords or a look do not prove support. Never claim photorealism or a renderer outcome without a test. Per-effect status is in the optical effect ledger in `references/lighting-3d-optics.md`; missing proof means unsupported.

## Steps

1. Fix look and light direction once before scene descriptions.
2. Per scene define setting, support/contact, depth planes, focal point and hierarchy; state light direction/softness, lit/shadow sides, highlights, contact shadows and depth consistently.
3. Keep labels in safe area outside moving-part sweep; check collisions before render; remove non-explanatory elements; record unavailable style or light in Limitation with fallback.

## Failure and fallback

If requested light, shadow, transparency or style is unsupported, keep composition/explanation with simpler consistent shading, contact shadow or plausible flat colour variation, and record Limitation. Do not promise photorealism, volumetric light, bloom or untested render results.
