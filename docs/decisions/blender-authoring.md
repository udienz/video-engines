# Blender authoring engine

Status: proposed, 2027-01-02. Implementation starts only after the Phase 0 spike passes.

## Why

Object needs that neither the visual library nor the free catalogs satisfy are generated as a
Sculta recipe. When the recipe loop exhausts its attempts, the scene shows a picture. Some of those
needs are shapes a parametric recipe cannot express well: booleans, bevels, subdivision, geometry
nodes. Blender has those operations and runs headless on CPU, so it can author a GLB without a
GPU or a display.

On the host's Intel UHD Graphics 630 the iGPU is usable only through a pinned legacy compute
runtime for OpenVINO; Vulkan compute hangs the GPU (PR #512). Cycles has no Gen9 backend
(oneAPI requires Gen12+). Blender authoring therefore uses the CPU only and needs no device
passthrough.

## Approaches considered

| Approach | Why not chosen |
| --- | --- |
| Do nothing: keep library, catalogs, Sculta, RootCause, Clipen and picture fallback | Some needs keep ending as pictures. Baseline for comparison. |
| **Blender as an authoring engine for objects** | Chosen candidate A. |
| Blender only for rigging humanoid characters | Chosen candidate B. It serves four characters and articulated objects, not the wider object supply; the humanoid rig already has a build script. |
| Blender to normalise or repair catalog GLBs | Hullyeah already shrinks and bakes over-budget models; no new supply. |
| Blender Cycles or EEVEE as a still renderer | Does not add a model; Cycles GPU is unavailable on UHD 630 and headless EEVEE inherits Vulkan risk. Jolteon already renders stills. |
| GPU cloud or iGPU acceleration | The iGPU adds nothing to modeling, rigging or export; cloud GPU is cost and operations for no added supply. |

The debug and repair path (Hullyeah, Jolteon, visual judge) stays as it is.

## Scope

In scope: one static mesh per need, authored by a model-written bpy script, exported as GLB,
checked and registered like every other generated model. The source script is kept in the
manifest as `source/model.py`.

Out of scope: rendering with Blender in production, GPU use, rigging or animation, replacing
Sculta for needs it currently satisfies, and changing humanoid characters.

## Design

**Selection.** `object` needs keep using Sculta first. When its attempt loop is exhausted for the
same demand, the demand is queued once for `blender` with its own bounded attempts; a failure then
ends in the existing picture fallback and reason codes. RootCause (`plant`, `rock`, `terrain`) and
Clipen (vector) are unchanged. The selection is server-side and recorded in the job params.

**Engine call.** A bounded child process like the other engines: fixed executable, empty
environment, working directory with only the script and a temporary directory, `prlimit` limits
that fit Blender (measured in Phase 0), a wall-clock timeout, and the output cap. Blender runs with
`--background --factory-startup --python-exit-code 1`; a fixed harness clears the default scene,
runs the model-written script, then exports the GLB with fixed settings (metres, no camera or
lights from the script, GLB output). The model-written script returns bytes only through the
harness; it never chooses the output path or the export options.

**Containment.** The script is untrusted model-written Python. It must not run with access to the
API container's filesystem, network or credentials. The call runs in a sandbox: non-root user,
closed network namespace, read-only root, writable only the per-call work directory, empty
environment. The Phase 0 spike decides the mechanism: bubblewrap inside the API image if it works
there, otherwise a separate authoring container with no credentials and no network. Without a
working sandbox the engine reports `engine.unavailable` and the demand falls back to a picture; it
never runs bare. An AST lint rejects obvious forbidden operations before the process starts as
defence in depth, not as the boundary.

**Prompt contract.** The authoring payload adds a curated reference of the allowed bpy subset,
the harness rules (units, origin, scale, no external files, no render call), one worked example,
and the reason for a previous failure; the existing attempt loop and the existing visual judge
stay. The engine exposes its version and digest in the manifest facts like the other engines.

**Checks and registration.** The exported GLB goes through `ve_contracts.model`, Hullyeah shrink
when over the triangle budget, translucency handling, Jolteon preview and the visual judge. What
passes is registered with `LicenseRef-VideoEngines-Generated`, the script as source, and the
engine identity in the manifest. A model that already passed is not built again.

**Pin and licence.** Blender 4.5 LTS is installed in the `engines` stage of
`infrastructure/docker/python-service.Dockerfile` for the API only, from the official Linux
x86-64 archive checked by SHA-256. Blender is GPL-3.0-or-later: `THIRD_PARTY_NOTICES.md` gets the
entry and the source offer, like Sculta. ARM64 stays without the binary and reports the engine as
not installed; nothing blocks a video there.

**Default on.** No setting is needed to enable the engine; it follows from the image and the
selection rule. If an owner switch is wanted later for cost control, it is one managed
server-authoritative setting with a default of on, read from the same contract as the other
`visual.model3d.*` keys.

## Preliminary evidence (2027-01-02, dev host i5-8500T)

Blender 4.5.18 LTS official Linux x64 archive, run headless with `--background
--factory-startup --python-exit-code 1`: a two-object bpy script (sphere and torus, 3,360
triangles) exported a 240,120-byte GLB in 0.67 s and passed `ve_contracts.model.validate`. The same
run succeeded with `prlimit --as` capped at 1536 MiB, the same address-space limit `engines.run`
uses. No GPU or display was used. Not yet tested: containment inside the API image, Hullyeah,
Jolteon and the visual judge on a Blender GLB, and the three real needs of the gate.

## Phases

1. Phase 0 spike, throwaway: three real needs that ended as pictures; hand-written bpy scripts
   run with the real binary; measure contract pass, Hullyeah, Jolteon, visual judge, wall time,
   peak RSS, GLB size and whether the sandbox works inside the API image. Gate: at least 2 of 3
   pass and median under about 10 minutes, or the approach stops.
2. Design closed: selection rule, containment mechanism, prompt contract, pin and licence.
3. Engine wrapper and image pin; generation and selection wiring; docs (`visual-acquire.md`,
   `development.md`, this record).
4. Tests: extend the existing engine and generation tests; unit tests run a fake engine so CI
   needs no Blender binary; only the image integration test uses the real one; tests prove a
   network or filesystem attempt is refused.
5. PREPROD acceptance: a video whose scene fell back to a picture shows the generated model;
   inspect the frame, manifest, digest and job timings. Rollback is reverting the commit; the
   registered assets stay valid.
