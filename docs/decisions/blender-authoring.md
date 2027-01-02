# Blender headless authoring engine

2027-01-02, [#894](https://github.com/udienz/video-engines/issues/894), draft
[#895](https://github.com/udienz/video-engines/pull/895). Design record for implementation. The
Phase 0 gate in section 7 is part of the design: if it fails, the work stops there and this record
is updated with the evidence. No code is written before the gate passes.

## 1. Decision

Add `blender` as a seventh engine of visual asset generation and a fourth authoring engine next
to Sculta, RootCause and Clipen. Blender 4.5 LTS runs headless (CPU only, no display, no GPU) on
a bpy script written by the existing chat router, exports one GLB through a fixed harness, and
the result passes the same checks as every other generated model: `ve_contracts.model`, Hullyeah,
Jolteon preview and the visual judge, plus BoneDry when the need names a movement. The script is
kept as the asset's source (`source/model.py`).

Sculta stays the first engine for object needs. Blender is tried once, with its own bounded
attempts, after the Sculta attempts are exhausted for the same demand. RootCause, Clipen,
BoneDry, Hullyeah and Jolteon keep their roles; rigging, animation and rendering with Blender are
out of scope. The engine is active by default, needs no setting or environment variable, and on
ARM64 reports itself unavailable so the demand falls back to a picture as today.

## 2. Why

### 2.1 Object needs that end as pictures

Production data from 27 to 31 December 2026 on `dell-5070-1` (30 failed `generate` jobs, read
from `result.error.detail.history`; saved in `tmp/failed-generate-jobs-7d.txt`) shows 27 Clipen
(vector) jobs and 3 Sculta (object) jobs ending with `generate.attempts_exhausted`. The Clipen
failures are a separate problem and are not addressed here. The object failures, plus the
funnel-bay demand recorded in `project/video-engines/notes/3d-egg/teluk-corong.md`, share one
shape: the object and its mechanism need geometry parts Sculta's recipe did not manage.

| Need | Jobs | Engine | What the attempts said |
| --- | --- | --- | --- |
| Sun photosphere with sunspot, cutaway and rising magnetic loops | `f03bf127`, `7a725283` | sculta | cutaway appears detached or misaligned; no visible cross-section; detached floating pieces; `PART_INTERSECTION` lint; `mat(): expected mesh`; loops stay static or only rotate with the sphere |
| Lusi mud volcano block with vent and subsurface | `27841428` | sculta | surface vent not visible; simplified block; volumetric parts intersect; `mat(): expected mesh`; BoneDry `expected ')' closing call to 'transition'` |
| Bay of Fundy funnel bay terrain block with moving water (demand `743340cd`) | `b9ba9baa` | sculta | water surface static; water does not flow to the mouth; parts pass through each other (water flow ridges / water body, water surface / right shore); three `motion.wrong` refusals |

All ended `model_generation_failed` and the scene fell back to its picture.

Sculta's language does have `union`, `intersect`, `move`, `smooth` and `bevel`; the argument is
not that it lacks operators. It is that the failures above are about many named parts, closed
cutaways and surfaces that must not pass through each other, and that the recipe loop ran out of
attempts on them. The same production week also shows Sculta succeeding on simple objects (the
chicken-egg recipe, `source/recipe.sculta`), so Sculta stays first for what it can build.

### 2.2 What Blender adds

Blender's Python API is a general modeller: exact booleans, bevels, subdivision surfaces, curves
converted to mesh, modifiers applied at export, per-object materials, and scene graphs with many
named objects. A script that builds a sun with a cutaway, a labelled inner core and separate
loop meshes is ordinary Blender work. The GLB export is deterministic and CPU only, and nothing
after the build changes: the model is validated, shrunk, previewed, looked at, registered and
proposed exactly like a Sculta model.

### 2.3 The iGPU does not help, and is not needed

The host GPU is an Intel UHD Graphics 630 (Gen9.5). On it the iGPU works only through the pinned
legacy OpenVINO runtime, and Vulkan compute hangs the driver (PR #512: `ErrorDeviceLost`, 11
resets). Cycles' oneAPI backend needs Gen12 or newer, so Cycles has no GPU backend on this
hardware. Modeling and glTF export in Blender are CPU code paths and touch no GPU. The iGPU
stays dedicated to OpenVINO as today; Blender needs no device passthrough, no Vulkan, no X
display.

### 2.4 Preliminary measurements (2027-01-02, dev host i5-8500T)

| Measurement | Result |
| --- | --- |
| Archive | `blender-4.5.18-linux-x64.tar.xz`, 377,791,068 bytes, sha256 `1109ac2261edee8d1074283ddefc6f150a7590e1d6c73ac00144ce64cc81ffad` (computed locally; cross-check against the published checksum in Phase 0) |
| Extracted | 1.2 GB; `blender` binary 163,637,944 bytes |
| Smoke build | two-object script (sphere 48x24, torus 48x12), 3,360 triangles: 0.67 s wall, `smoke.glb` 240,120 bytes, passed `ve_contracts.model.validate` |
| `prlimit --as` | same run succeeded at 1536, 4096 and 8192 MiB; `--fsize` 100 MiB, `--core=0` |
| Host namespaces | `unshare -n` denied (`Operation not permitted`); `unshare -Ur -n` and `-Ur -n -m` with tmpfs `/tmp` succeeded; `bwrap` not installed on the host |

Not yet tested, and exactly what the gate exists for: containment inside the API image,
Hullyeah, Jolteon and the visual judge on a Blender GLB, BoneDry on a Blender GLB, and the three
real needs.

## 3. Goals and non-goals

Goals:

1. A demand that Sculta cannot build has one more way to get a model before the scene falls back
   to a picture.
2. The result is indistinguishable to the rest of the system from any other generated model: same
   contract, same checks, same registration, same manifest, same look approval, same fallback
   and reason codes when it fails.
3. A model-written Python script never runs outside a working sandbox; when no sandbox works on
   the host, the engine is unavailable and the demand falls back to its picture.
4. No new administrative step for the owner: no toggle to find, no environment variable, no
   migration.
5. Sculta's existing behaviour and successes are unchanged.

Non-goals:

1. Blender as a renderer (Cycles, EEVEE) or as a still/preview renderer. Jolteon keeps that job.
2. Blender for rigging or animating humanoids, or for skinned models. `assets/humanoid` keeps its
   development-time Blender script, which is not part of the runtime image.
3. Replacing Sculta, RootCause or Clipen, or changing which engine a successful demand uses.
4. GPUs, Vulkan, X11, Wayland or offscreen GL.
5. Paid 3D generation services.
6. Fixing Clipen's vector failures.
7. Publishing or approving anything automatically; the existing review rules stay.

## 4. Options considered

| Option | Verdict |
| --- | --- |
| Do nothing: library, catalogs, Sculta, RootCause, Clipen and picture fallback | Baseline. The three needs above stay pictures. |
| **Blender as a headless authoring engine for objects** | **Chosen (candidate A).** Adds the missing geometry capability with no new service and no GPU. |
| Blender only for humanoid rigging | Candidate B, ranked second. It serves four characters and articulated objects, not the object supply that failed, and the humanoid rig already has a development-time build script. Revisit separately. |
| Blender to normalise or repair catalog GLBs | Hullyeah already fits models to the render contract; no new supply. |
| Blender Cycles or EEVEE as a still renderer | Adds no model. Cycles GPU is unavailable on UHD 630; headless EEVEE goes through Vulkan, which hangs this GPU. Jolteon already renders stills. |
| Cloud GPU pods or a render service | Cost and operations for a step that does not touch the GPU. |
| Blender as a first engine for all `object` needs | Would put slower, sandboxed execution in front of Sculta's fast successes. Rejected: Sculta first, Blender after exhaustion. |

## 5. Design

### 5.1 Where it fits

```
demand (open) -> catalog search -> generate job (engine chosen server-side)
    engine in {clipen, rootcause, sculta, blender}
      author:   chat router answers Recipe {suitable, parts, recipe, motion, moments}
      build:    engine builds bytes (Blender: run script in sandbox -> GLB)
      check:    ve_contracts.model -> Hullyeah fit -> translucency -> packs.build
      look:     Jolteon preview -> visual judge
      motion:   BoneDry script -> animate -> motion_sheet -> judge (when movement is required)
      register: new version, source file, procedural manifest -> propose to demand
```

`blender` is a new branch inside `services/api/src/ve_api/visual_assets/generation.py`, with the
engine wrapper in a new module `services/api/src/ve_api/visual_assets/blender.py` (thin, next to
`engines.py`) and the selection rule in
`services/api/src/ve_api/visual_assets/demand_search.py`. The router, the look prompts, the
registration, the fallback and the API surface do not change.

### 5.2 Selection and retry budget

- Unchanged: vector categories go to Clipen (`demand_search._queue_generation`); a still plant,
  rock or non-moving terrain need goes to RootCause. Nothing routes those needs to Blender.
- Object needs keep starting with Sculta: the existing rule (`engine = "sculta"`, up to
  `MAX_ATTEMPTS = 3` model attempts and 3 motion attempts, with the existing `FREE_UNREAD = 2`
  allowance for scripts that do not parse).
- When a Sculta job ends `generate.attempts_exhausted` and the final refusal is handled in
  `demand_search._regenerate`, the demand gets one Blender job instead of `_give_up`:
  - only if the failed job's engine was `sculta`;
  - only if `blender.can_run()` is true (binary present and the sandbox self-test passes, see
    5.8); and
  - only if this demand has never had a Blender job (`search` carries no `blender_round`).
  The Blender job is queued with `engine="blender"`, a fresh empty history, `round` one higher,
  and `search["blender_round"]` set to the job id so it cannot repeat. Its history holds refusal
  codes exactly like a Sculta job; after `MAX_ATTEMPTS` model refusals it ends
  `generate.attempts_exhausted` and the existing path continues unchanged: moving needs get the
  one `still_ok` re-search, then `_give_up` sets `model_generation_failed` (or
  `generation_engine_unavailable` when the step code is `generate.engine_unavailable`).
- `generate_until` is not extended for the Blender job: the extra time a Video waits is granted
  once, as today. A slow Blender job may finish after that time; the job still records its
  result, and the demand's state machine handles it like any other late result.
- A Blender failure never returns to Sculta.
- A demand that already succeeded with a Sculta model never sees Blender. A model that passed is
  not built again.

### 5.3 Engine call and harness

New module `visual_assets/blender.py`:

- Constants: `VERSION = "4.5.18"`, `ARCHIVE_SHA256`, the binary path
  `/opt/video-engines/engines/blender/blender` (overridable only through the existing
  `VE_ENGINES_HOME` layout used by `engines.binary`), and the memory cap measured in Phase 0.
- `installed()`, `digest()` and `can_run()` in the same shape as `engines`.
- `build(script: str, folder: str) -> bytes`: the only public call. Steps: (1) `ast.parse` and the
  AST lint (5.4); on refusal raise `BuildError("blender.invalid_recipe", detail)` before any
  process starts. (2) Write `model.py` and the fixed `harness.py` into the per-call work
  directory. (3) Run the sandboxed command (5.8) with `cwd` the work directory, `env={}`,
  wall-clock timeout 300 s, `prlimit` inherited from the wrapper, `nice`. (4) On timeout raise
  `blender.timeout`; on non-zero exit raise `blender.invalid_recipe` with the last 1500
  characters of stdout+stderr; on success read `out.glb`, and if missing or empty raise
  `blender.no_output`; return the bytes.

Blender command line, fixed:

```
blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python /work/harness.py -- /work/model.py /work/out.glb
```

`harness.py` is shipped inside the API image and copied into each work directory; it is not
written by the model. It does only this:

1. Resets the scene to empty (removes default cube, camera and light).
2. Runs `model.py` with `runpy` under the name `model`, with the working directory `/work`.
3. Checks the scene has at least one mesh object and raises with a clear message otherwise.
4. Makes all mesh objects visible and selected for export, and drops cameras, lights, and any
   non-mesh object.
5. Exports with fixed options: `export_scene.gltf(filepath=out, export_format="GLB",
   export_apply=True, export_yup=True, export_animations=False, export_cameras=False,
   export_lights=False, export_skins=False, export_morph=False, export_extras=False,
   export_draco_mesh_compression_enable=False, use_selection=True)`.
6. Prints one marker line with the triangle count and object count; exits 0. Any exception exits
   non-zero because of `--python-exit-code 1`.

The script never receives the output path as a choice and cannot change export options. The
harness does not import anything outside `bpy`, `runpy`, `sys`, `os`.

Units and orientation: the script works in Blender metres and Blender Z-up; the glTF exporter
writes Y-up as the contract and every renderer already expect. Object names become glTF node
names and are what BoneDry addresses.

### 5.4 Script contract and prompt

- The router answers the same `Recipe` model already used for Sculta and RootCause, with no
  schema change: `suitable`, `parts` (<= 40), `recipe` (<= 65,536 bytes, here the Python
  script), `motion` and `moments` as for Sculta.
- New prompt `BLENDER_PROMPT` in `generation.py` (English, like the other prompts) and a payload
  built in `_brief` for `engine == "blender"`: object, alternate names, features, required
  movement, narration, the curated reference, one worked example, the previous script and the
  previous refusal reason (the existing attempt loop already passes `previous` and the lint).
- The curated reference and the worked example live in the repository beside the author prompt
  (`visual_assets/recipes/blender_example.py`, read like `thermometer.sculta`), because Blender
  has no `spec` subcommand. The reference covers: scene reset, creating meshes from
  `bmesh`/`from_pydata`, primitives, transforms (`mathutils`), booleans (exact solver),
  bevel, subdivision and solidify modifiers, curves converted to mesh, materials with principled
  BSDF base colour/roughness/metallic, naming every part, and the export rules. It states the
  allowed imports and refused calls so the router does not have to discover them.
- Allowed imports: `bpy`, `bmesh`, `mathutils`, `math`. Refused by the AST lint (defence in
  depth, not the security boundary): any other import module name; calls or attribute access to
  `open`, `eval`, `exec`, `compile`, `__import__`, `input`; `bpy.ops.wm.*`, `bpy.ops.import_*`,
  `bpy.ops.export_*`, `bpy.ops.render.*`, `bpy.ops.script.*`, `bpy.ops.preferences.*`,
  `bpy.ops.file.*`; `bpy.data.images.load`, `bpy.data.libraries.load`, `bpy.data.texts.load`;
  `__subclasses__`, `__globals__`, `__builtins__`. The lint works on the AST, so strings and
  comments do not trigger it. A refused script is reported as `blender.invalid_recipe` with the
  refused line, and counts as a cheap unread attempt like Sculta's parse errors.
- No reading or writing files, no network, no subprocess, no randomness seeding from the clock
  that changes the shape; the reference says so and the sandbox enforces it.

### 5.5 Movement with BoneDry

Two of the three gate needs involve moving parts (sun loops rising and piercing the
photosphere; funnel-bay water flowing), and Sculta already solves motion by writing a BoneDry
script against named parts of the built GLB. Blender output goes through the same path:

- `_build` currently restricts the motion branch to `engine == "sculta"`; it widens to
  `engine in ("sculta", "blender")`: `_brief` includes `motion_reference` and the landform note
  when the need names a movement, `_moving` runs `engines.animate(body, script)` (BoneDry),
  `contract.validate`, `motion_sheet` and the motion judge, and refused motion is retried up to
  three times independently of the model attempts. `made.motion` and `source/motion.bd` are
  recorded exactly as for Sculta.
- `built_parts` (`engines.places`) is currently recorded for Sculta only to tell the next
  attempt where each part ended up. For Blender this is enabled only if Phase 0 confirms that
  the GLB-to-Blender axis conversion matches; otherwise the motion author works from the names
  in the script and the BoneDry error detail. This is an open point, not a dependency.
- If Phase 0 shows BoneDry cannot rig a Blender GLB, the first release is static-only: Blender is
  offered for needs without moving actions, and needs with actions keep today's path. The gate's
  third need then counts as static geometry only and the decision is recorded here before
  implementation starts.

### 5.6 Checks, registration and manifest

`_model(engine, source)` gains one branch: for `blender`, build via `blender.build`, keep the
script as source with suffix `py` (instead of `sculta.prepare`/`sculta.build`). Everything after
it is shared code, unchanged: `engines.within_contract` (Hullyeah; `hullyeah.texture_lost` and
`hullyeah.appearance_changed`), `engines.blend_translucent`, `packs.build` (normaliser and
`ve_contracts.model.validate`), Jolteon preview (`engines.render(..., sheet=True)`). For
`blender` there is no second previewer: if Jolteon fails the build is refused, it does not fall
back to a Sculta PNG.

`_register` writes, for `engine="blender"`:

- file `source/model.py` (role `source`, media type `text/plain` as today), plus
  `source/motion.bd` when a motion was accepted;
- manifest `procedural`: `engine: "blender"`, `engine_version: "4.5.18"`,
  `engine_sha256` from `blender.digest()`, `engine_license: "GPL-3.0-or-later"`,
  `recipe_sha256` of the script, the author model and `motion: "bonedry@<version>"` when present,
  plus the existing factual fields (`stylised: true`, `accuracy: "schematic"`, licence
  `LicenseRef-VideoEngines-General`, preview renderer). The `_engine_facts` mapping gains
  `blender` (`VERSIONS`, `LICENSES` entries in `blender.py` or `engines.py`).

### 5.7 Failure codes

| Code | Where | Meaning | Next step |
| --- | --- | --- | --- |
| `blender.invalid_recipe` | `blender.build` | AST lint refused, Python syntax error, or Blender exited non-zero (detail = tail) | refusal to the author, cheap unread attempt |
| `blender.timeout` | `blender.build` | 300 s wall clock passed | refusal, counts as an attempt |
| `blender.no_output` | `blender.build` | exit 0 but no `out.glb` | refusal, counts as an attempt |
| `engine.unavailable` | `blender.build` / `can_run` | binary missing or sandbox refused to start | step code `generate.engine_unavailable`; demand ends `generation_engine_unavailable` (no job is queued when `can_run` is false at selection time) |
| `model.*`, `motion.*`, `bonedry.*`, `hullyeah.*`, `pack.*` | shared checks | unchanged | existing loop |

The codes follow the existing naming: the script's own failures use `blender.invalid_recipe` so
the existing `FREE_UNREAD` rule applies; the shared visual-judge codes
(`model.damaged`, `model.other_object`, `model.primitive`, `model.misread`, `motion.wrong`,
`motion.collision`) are the same strings on any engine.

### 5.8 Containment

The script is untrusted model-written Python; Blender's embedded Python can open sockets,
read files, import modules and spawn subprocesses. The boundary is an operating-system
sandbox, not the lint.

Requirements for every run:

- non-root (the API container already runs as uid 10001);
- closed network namespace;
- read-only root filesystem; writable only the per-call work directory and a fresh `/tmp`;
- the Blender tree mounted read-only; nothing else from `/opt/video-engines`, no database or
  Redis credentials, no secret environment variables (`env={}`);
- no new privileges, capabilities dropped, no core dumps;
- inherited `prlimit`: wall clock 300 s, CPU 4x wall as `engines.run` does, address space from
  the Phase 0 measurement (1.5 GiB already passes a small scene; the cap is set to the measured
  peak with margin and at most 4 GiB), file size 100 MiB, no core;
- stdout/stderr kept only as the tail for error detail.

Preferred mechanism: `bwrap` (bubblewrap) installed in the API image, one process per call:

```
bwrap --unshare-all --die-with-parent --new-session --clearenv \
  --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /bin /bin \
  --ro-bind /opt/video-engines/engines/blender /opt/video-engines/engines/blender \
  --bind <workdir> /work --chdir /work --proc /proc --dev /dev --tmpfs /tmp \
  --cap-drop ALL -- /opt/video-engines/engines/blender/blender <fixed args>
```

with `prlimit` outside `bwrap`. `--unshare-all` includes the user, network, PID, IPC, UTS and
cgroup namespaces; the host check showed plain `unshare -n` is denied but `unshare -Ur -n` and
`-Ur -n -m` work, so the user namespace is required and expected.

Phase 0 test, before any production code: run that command in the real API container built
from the compose file. Docker's default seccomp profile may reject `unshare`/`clone` with
`CLONE_NEWUSER`; if it does, bwrap fails with a namespace permission error.

If bwrap fails inside the API container, the fallback is a dedicated authoring container from
the same image on the same host, used only for Blender calls:

- `network_mode: "none"`, read-only root, `tmpfs` work directory, `cap_drop: ALL`,
  `no-new-privileges`, memory and PID limits, no secret environment, no bind mount of the
  database, artifacts or the API filesystem; the only shared path is a per-call spool directory
  holding `model.py`, `harness.py` and `out.glb`;
- a small loop (a script in the image, started as the container command) picks a request
  directory, runs Blender with `prlimit` inside the already isolated container, writes
  `out.glb` or `error.txt` and an exit marker;
- the API writes the request, waits with the 300 s timeout and reads the result; no Docker socket
  is accessible from the API.

If neither mechanism works on the host, the engine does not run there: `blender.can_run()` returns
false, selection skips Blender and no job is queued, and the demand follows today's path to a
picture. Running Blender scripts directly in the API container without a sandbox is never an
option.

`can_run()` is a process-wide cached self-test: binary exists and a trivial sandboxed run
(`true` under the same bwrap arguments, or a ping request to the authoring container) succeeds.
It is checked cheaply at selection time. A failure discovered at build time maps to
`engine.unavailable` and ends `generation_engine_unavailable`.

### 5.9 Pin, image and licence

- `infrastructure/docker/python-service.Dockerfile`, stage `engines` (only for
  `SERVICE_PACKAGE=ve-api`): download the official Blender 4.5 LTS Linux x64 archive, verify the
  SHA-256 pinned in the Dockerfile (cross-checked with the `.sha256` published next to the
  archive), extract to `/opt/engines/blender`, delete the archive. The final stage copies
  `/opt/engines` to `/opt/video-engines/engines` as today.
- Final stage: add the apt runtime libraries Blender needs headless (`libgl1`, `libx11-6`,
  `libxi6`, `libxxf86vm1`, `libxfixes3`, `libxrender1`, `libxkbcommon0`, `libsm6`, `libice6`,
  `libegl1`, `libgomp1` is the measured starting list from `ldd`; Phase 0 records the exact
  minimal set for the image base).
- `bwrap` package (`bubblewrap`) in the final stage if the preferred mechanism is kept.
- ARM64 keeps the existing `else` branch: no Blender binary, `installed()` false, engine
  unavailable, videos still produced.
- Blender is GPL-3.0-or-later. `THIRD_PARTY_NOTICES.md` gets an entry with the version, the
  source archive URL and the corresponding-source offer, like the Sculta entry. Running Blender
  as a tool to produce a GLB does not put the GLB or this repository under the GPL, which is the
  same reading as the Sculta entry. The image grows by roughly the extracted tree (about 1.2 GB),
  which is recorded in the PR with the measured image size before and after.

### 5.10 Default on, no step for the owner

No setting, flag, environment variable or UI action turns the engine on or off. It follows from
the image (binary present) and the selection rule. Nothing new is added to `visual.model3d.*`
and the settings document generation does not change. If an owner was wanted later to turn
Blender off (for instance to save CPU), it would be one managed server-authoritative setting
with a default of on and recovery text, on the same contract as the other keys; that is not
part of this change.

## 6. Implementation map

| Path | Change |
| --- | --- |
| `services/api/src/ve_api/visual_assets/blender.py` (new) | constants (version, archive sha, memory cap), `installed`, `digest`, `can_run`, AST lint, `build`, harness template |
| `services/api/src/ve_api/visual_assets/engines.py` | nothing required; `VERSIONS`/`LICENSES` may gain `blender` if the manifest facts are read from there |
| `services/api/src/ve_api/visual_assets/generation.py` | `_brief` branch and `BLENDER_PROMPT`; `_author`/`_model` branch; motion gate widened to `("sculta", "blender")`; `_engine_facts` and `_register` source suffix `py` and `source/model.py`; landform note for Blender moving terrain |
| `services/api/src/ve_api/visual_assets/demand_search.py` | after Sculta `attempts_exhausted`, queue one `blender` job when `can_run()` and not already tried; set `search["blender_round"]` |
| `services/api/src/ve_api/visual_assets/recipes/blender_example.py` (new) | the worked example attached to the prompt |
| `infrastructure/docker/python-service.Dockerfile` | Blender archive pin and extraction in `engines`; apt libs (+ `bubblewrap` if used) in the final stage |
| `THIRD_PARTY_NOTICES.md` | GPL-3.0-or-later entry with source offer |
| `docs/architecture/visual-acquire.md` | "enam engine" to "tujuh engine"; Blender row in the engine table; selection and fallback sentence |
| `docs/development.md` | image size/engines note if it lists engines or image contents |
| `docs/decisions/blender-authoring.md` | this record, updated with Phase 0 results |

No change to: `packages/contracts`, the database schema, the API routes, the dashboard, the
runner skills, the renderers, `visual.model3d.*` settings.

## 7. Phase 0 gate

Throwaway code only (a scratch directory outside the repository; nothing merged). Runs before
Phase 2 starts. The three needs, taken from production records:

1. Sun photosphere with sunspot, cutaway and magnetic loops (`f03bf127`); moving loops required.
2. Lusi mud volcano block with vent and subsurface (`27841428`); static.
3. Bay of Fundy funnel bay terrain block with five moving water actions (`743340cd`,
   `b9ba9baa`); moving water required.

For each need:

- write a bpy script by hand and run it through the exact harness and sandbox that the design
  proposes, in the real API container (or the authoring container fallback), on the dev host;
- measure: wall time, peak RSS, GLB size, triangle count, pass/fail of `ve_contracts.model`,
  Hullyeah (`within_contract`), `packs.build`, Jolteon preview render, the visual judge call
  (a real model call with `PREVIEW_PROMPT` and the rendered sheet), and for needs 1 and 3 the
  BoneDry rig (`engines.animate`), `motion_sheet` and motion judge;
- also test the sandbox in the API image explicitly: a script that opens a socket, reads
  `/etc/passwd`, spawns a subprocess and writes outside the work directory must fail all four;
- also measure the minimal apt library set and the image size delta.

Gate (all must hold):

- at least 2 of 3 needs produce a model that passes the contract, Hullyeah, Jolteon preview and
  the visual judge; if moving framing fails only on BoneDry, the static-only scope of 5.5 may be
  adopted and the gate is evaluated on static geometry;
- median wall time under about 10 minutes per build-and-judge cycle;
- the sandbox test passes inside the API image with one of the two mechanisms of 5.8; an
  untested sandbox is not a pass;
- peak RSS fits the proposed memory cap.

If the gate fails, the recommendation is to stop: this record is updated with the measurements,
the issue and PR are closed as not planned, and no production code is written. If it passes, the
measured numbers (memory cap, apt packages, times, image delta, axes behaviour, BoneDry result)
are written into this record before implementation begins.

## 8. Test plan

Extend existing tests first; new files only if no existing file fits. The PR names the `Test
impact` section.

Unit tests (`tests/unit/test_asset_engines.py`), with a fake binary and fake sandbox wrapper
under a temporary `VE_ENGINES_HOME`, so CI needs no Blender binary:

- `blender.build` runs the exact fixed command and harness arguments, with `env={}` and the work
  directory as cwd; the script is written to `model.py`; the output is read from `out.glb`;
- timeout -> `blender.timeout`; non-zero exit -> `blender.invalid_recipe` with the tail; exit 0
  without `out.glb` -> `blender.no_output`; missing binary or failed `can_run` ->
  `engine.unavailable`;
- AST lint: accepts the worked example; refuses `import os`, `import socket`, `import
  subprocess`, `open(...)`, `eval`, `exec`, `__import__`, `bpy.ops.wm.open_mainfile`,
  `bpy.ops.import_scene.gltf`, `bpy.ops.export_scene.gltf`, `bpy.data.images.load`,
  `bpy.data.libraries.load`, `__subclasses__`; strings and comments containing those words do not
  trigger it.

Integration tests (`tests/integration/test_model_search.py`, whose `World` fixture already
fakes the engines):

- three Sculta refusals queue one `blender` job, with round + 1, fresh history and
  `search["blender_round"]`; a second exhaustion does not queue another Blender job;
- Blender refusals end in `model_generation_failed` and the picture path, never back to Sculta;
- a Blender success registers with `engine: "blender"`, `source/model.py`, engine facts, and goes
  through the same look and proposal as Sculta;
- `can_run()` false -> no Blender job, existing picture fallback;
- a RootCause or Clipen demand never selects Blender;
- a moving need goes through the BoneDry path for Blender exactly as for Sculta (when 5.5 is
  enabled).

Image test (only in the job that has the built API image, skipped elsewhere): the real binary and
real sandbox: a valid script produces a contract-passing GLB; the four sandbox-escape attempts
(network, read `/etc/passwd`, subprocess, write outside workdir) fail; a script that loops
forever is stopped by the timeout; a script that allocates without bound is stopped by the memory
limit.

## 9. Rollout, acceptance and rollback

- Merge the implementation behind the normal review; the engine is on by default in the image
  with no owner action.
- PREPROD acceptance: reopen one earlier failed object demand (sun, mud volcano or funnel bay)
  on a PREPROD deployment of the branch. Accept when: the job params show `engine: "blender"`;
  the registered version's manifest carries the engine facts; the source file is
  `source/model.py`; the renderer shows the model in the scene where the picture used to be,
  checked in an extracted frame; the job's history shows Sculta refusals followed by the Blender
  attempt; and a forced failure path (script refused, timeout, or sandbox disabled) still ends
  with the picture and the same reason codes as today. At least one accepted model in PREPROD
  must come from a script written by the real router in production, not the hand-written gate
  scripts.
- Then production as usual.
- Rollback: revert the merge commit. There is no migration and no stored state that needs
  reversing. Registered assets with `engine: "blender"` remain valid models (their GLB is in
  artifact storage and passes the contract) and keep rendering; no further Blender jobs are
  queued. Dropping the binary is a separate Dockerfile revert if the image size is a problem.
- No legacy migration, no flag cleanup, no owner setting to reset.

## 10. Risks and open points

- **Router-written scripts are untested until PREPROD.** The gate uses hand-written scripts,
  which proves the engine and the pipeline, not that the production model writes good bpy. The
  first real measure is the PREPROD acceptance; the existing three-attempt refusal loop and the
  `FREE_UNREAD` allowance bound the cost when it writes badly. If the router writes poor scripts
  in PREPROD, the engine stays correct but useless, and the next step is prompt and reference
  work, not a new engine.
- **Sandbox inside the API container is unproven.** Docker's default seccomp may block user
  namespaces. The dedicated authoring container fallback works but adds a compose service and a
  spool protocol; its need and cost are decided by the Phase 0 test.
- **Image size and build time.** About 1.2 GB extracted plus apt libraries; CI image builds get
  slower and the dev host has 30 GB free on `/`. Measured in Phase 0 and reported in the PR.
- **Memory cap.** 1.5 GiB passes a toy scene; real boolean-heavy scenes may need more. The cap
  is fixed from the gate measurement, not guessed.
- **BoneDry and Hullyeah on Blender GLBs.** Untested until the gate. Known risk: Hullyeah's
  optimiser has been observed renaming nodes on other inputs in an older version; if names do
  not survive the shrink, motion scripts must address final names. The gate and the image test
  measure it; the static-only fallback of 5.5 covers a negative result.
- **Coordinate conventions.** `engines.places` assumes Z-up recipe coordinates converted from
  Y-up GLB. Whether Blender's exporter output matches is checked in the gate; nothing depends on
  it except the optional `built_parts` hint.
- **Blender version upkeep.** A pinned LTS release needs a digest and notice bump when it is
  replaced; the version is recorded in every manifest, so bumping is traceable. 4.5 LTS is the
  long-term branch at the time of this record.
- **CPU contention.** Blender builds run on the same host as the API and workers; a 300 s wall
  cap and `nice` keep one job bounded. Concurrent Blender jobs are bounded by the existing job
  claim concurrency, not a new limit.

Open points that Phase 0 must answer before Phase 2, in one place: sandbox mechanism inside the
API image; exact apt library list; memory cap; BoneDry result and node-name survival through
Hullyeah; whether BoneDry works at all (static-only decision if not); axis match for
`engines.places`; image size delta; gate pass/fail with numbers.
