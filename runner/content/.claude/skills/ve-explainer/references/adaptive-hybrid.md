# Adaptive hybrid and engine combinations

## Scope

Plans mixing representations (for example 3D environment with 2D labels or 2.5D cross-section
layers), mixed-engine capability chains, and recommendation/fallback across them. Use when more
than one representation is planned or a hybrid scene combines modalities.

## When to read

Read once before planning scenes for any multi-representation or hybrid plan, or when engine
capabilities are split across several tools. For a single-representation plan read only that
representation's module; do not load this module unless a hybrid or mixed-engine choice is
actually planned. Load only the representation modules for modalities actually present.

## Supported techniques

- Choose each scene's representation by what it must show: 2D for diagram clarity, 2.5D when
  independently moving layers or depth clarify the mechanism, 3D when physical shape, volume,
  spatial relationships or mechanical joints make a material difference. A hybrid is allowed.
- Combine capabilities only when each supplies a needed capability. Record the supplied
  capability, intended artifact/representation and prerequisites for each choice.
- Use combinations as guidance, not mandatory execution dependencies. Do not call all six
  engines for every scene. When one capability is missing, use the fallback rather than adding
  an engine that does not supply it.

| Subject | Suitable combination |
|---|---|
| Mechanical pump | Sculta + Hullyeah + BoneDry + suitable renderer |
| Geological environment | RootCause + Sculta + Clipen when a cross-section is needed |
| Tsunami mechanism | RootCause or Clipen for terrain or cross-section, layered wave motion, supported renderer |
| Astronomy | Detailed planetary assets, appropriate material appearance, orbital and illumination choreography |
| Plant mechanism | RootCause + supported object or layer animation |
| Abstract scientific concept | Clipen + supported motion composition |

Remotion and HyperFrames remain possible downstream composition renderers; this skill does not
need their internal APIs. If a host uses another renderer, recommend capabilities in the same
general terms. Write Engine recommendation with the suitable engine or combination and what
capability it supplies. Leave it optional rather than forcing a tool that is not installed.

## Steps

1. List each scene and mark the modality of each layer or component: 2D diagram, 2.5D layer,
   3D object/terrain, authentic footage or still.
2. For a hybrid scene define which modality owns each causal change, how layers register in
   scale, view, position and light, and which fixed reference keeps them aligned.
3. Keep one anchor, one look and one colour meaning across modalities. State transitions only
   when they carry state across the cut.
4. Select only capabilities needed for each modality. Avoid decorative 3D or layers added just
   to use a tool.
5. Give each modality a fallback that preserves objective and causal sequence, and record
   unsupported cross-modal effects (for example simulated fluid or precise 3D-to-2D occlusion)
   in Limitation.

## Unsupported or unproven on this path

- Do not assume a 2D overlay can occlude a 3D object correctly, that cameras match, that
  lighting matches, or that separate engines share coordinates, units or timing without host
  support.
- Do not invent a pipeline adapter or force a capability chain not supplied by the host.
- Do not claim hybrid output quality or runtime success from a plan alone.

## Example

A coastal mechanism uses a fixed 3D or textured terrain layer, independently movable 2.5D water
surface and wave-front layers, and short 2D labels; only water layers move. The shore remains
the common reference across modalities. If terrain creation is unavailable, retain the closest
licensed fixed terrain; if layer motion is unavailable, use sequential schematic states of the
same layers and view. Every engine recommendation states the supplied capability and remains
optional.

## Failure and fallback

If one modality is unavailable, keep the same objective and causal order with the remaining
supported modality: render the scene as a layered 2.5D cross-section, a scientific 2D diagram,
or sequential explanatory states. Preserve the fixed reference and label illustrative elements.
Record missing capabilities and cross-modal gaps in Limitation; never replace a mechanism with
a still, zoom or decorative hybrid shot.
