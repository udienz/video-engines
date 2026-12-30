# Optional Sculta authoring

2026-12-15, [#373](https://github.com/udienz/video-engines/issues/373). APPROVE WITH CHANGES.
Use a pinned native process for strict geometry and GLB and a pinned Node subprocess
for PNG on a generation-enabled Studio API host. The scene upload already creates
options and registers assets. Keeping this there preserves explicit selection,
the 12-image limit, 8 MiB bundle limit and ordinary offline rendering.
Real footage remains necessary for evidentiary scenes. These previews are conceptual.

## Reproduction on Debian 13 x86-64

Verified on Dell with Node 22, util-linux and the existing Python workspace.
A fresh OS install was not tested. From the repository root in an isolated shell,
use a fresh directory. Install as an administrator, then mount read-only to the
unprivileged generation host. The writable scratch copy below is for probes only.

```bash
set -eu
export VE_SCULTA_HOME="$(mktemp -d)"
cp scripts/sculta/{alpha.mjs,*.sculta} "$VE_SCULTA_HOME/"
cd "$VE_SCULTA_HOME"
curl -fsSLo native.tgz https://github.com/wrong-nebula/sculta/releases/download/v0.5.1/sculta-linux-x86_64-musl.tar.gz
curl -fsSLo web.tgz https://registry.npmjs.org/sculta-3d/-/sculta-3d-0.5.1.tgz
echo '21dab1a66b001a521b266c1b82877d50501f5e684f0ff15185d5ae989104d10d  native.tgz' | sha256sum -c -
echo '07fe23af72bcc8f5af3820520cb3b142917b3b7a678d0deaf8663b57b9b193f1  web.tgz' | sha256sum -c -
tar xzf native.tgz sculta
tar xzf web.tgz
./sculta --version
./sculta eval --no-fs --strict --scene --out x.glb --render x.png --size 1080 --view iso - < ring.sculta
node alpha.mjs < ring.sculta
sha256sum x.glb alpha.png
cd -
```

## Gates

- G1 and G4 pass. Static Linux 0.5.1, CPU only. Piping
  `a = box(1,1,1)`, `a = box(1,` and
  `a = revolve([(0.2, 0), (1, 0), (0.2, 1), (1, 1)])` individually
  to `./sculta eval --strict -` gave 0, 1 and 3 (self-intersection).
  `eval --bad -` gave 2. The next valid model succeeded.
- G2 passes. GLB 2.0 with named ring or east/hub/north/south/west nodes,
  no authored material, texture or external buffer. Use neutral shading.
- G3 passes via WASM. Native `--transparent` returned 2. Comparing
  FFmpeg RGBA pixels against the WASM mask, keying the first RGB triple
  misclassified 881304 and 760426 pixels on the gradient. WASM gave
  882384 and 761506 fully transparent pixels respectively.
- G5 passes. Three fresh processes per input produced identical bytes
  including geometry, node names and alpha. SHA-256 values below.
- G6 conditional. [Pinned source and license](https://github.com/wrong-nebula/sculta/blob/v0.5.1/LICENSE)
  and package metadata indicate GPL-3.0-or-later. Section 2 ties output coverage
  to its content. We found only IHDR/IDAT/IEND in the PNGs and generated geometry
  plus generator metadata in GLBs. No copied artwork or source was apparent.
  Keep source rights and attribution records. No vendored generator or application
  linkage. The optional JS bridge loads GPL code inside Node. Process separation
  alone does not settle distribution obligations. Obtain license review before
  shipping the bridge with the package or redistributing tools or uncertain outputs,
  including notice and corresponding source obligations.

| Model | Bytes | Triangles | SHA-256 |
|---|---:|---:|---|
| ring GLB |19664|1024|15a617f465f234b414abb4193c130ecb4c8082a002d7675a17c7876ef469d29a|
| ring PNG |489006| |d9915ee0c045352f92c9d1e0ff3dd2b6b8738a0e004fd354be103b5281362f5c|
| assembly GLB |7636|136|dc45e3576fdab780d11b99e504c43575d110fdc7414286d2fa49a4b77fcecd0f|
| assembly PNG |79313| |43311f29e70aa735019e7dfab646dd99f280ace42a962d1107715aa12f2f379c|

Since 0.5.1 (upgraded 2026-12-26) the GLB JSON carries `extras` metadata (units,
per-node statistics, analytic surfaces). Geometry is unchanged, but files with many
flat faces grow: a 1576-triangle test model went from 62880 to 156756 bytes. The
preview renderer also shades lighter than 0.4.7. The native and package hashes of
G3 and the timings under "Measured on Dell" were measured on 0.4.7.

## Rollout and rollback

Deploy compatible render workers before producers. Enable Studio last.
Set VE_SCULTA_HOME only for generation. Keep Node on PATH.
VE_SCULTA_TIMEOUT_SECONDS (15), VE_SCULTA_CPU_SECONDS (8) and
VE_SCULTA_MEMORY_MIB (4096 virtual address space) apply per process.
One generation at a time uses a PostgreSQL advisory lock. Upload a .sculta
file as text/x-sculta on a Studio scene with a current picture. Select the
candidate explicitly. On failure use the correlation ID and retry after fixing
limits, source or installation, or upload an ordinary image. Remove the variable
to disable fresh generation. Cached outputs remain usable by source, settings
and version. Retain the artifact store and avoid scheduling new model bundles
before reverting workers.

## Upgrade procedure and rollback

Upstream stable is reported by `.github/workflows/upstream-watch.yml`
(`scripts/upstream_watch.py`, configuration in `config/upstream-watch.json`), which keeps one
tracking issue and never upgrades anything by itself. Last upgrade 2026-12-26:
0.4.7 to 0.5.1 ([#652](https://github.com/udienz/video-engines/issues/652)).

When a newer release appears, do this in one branch and one pull request:

1. Read the release notes and decide whether the change reaches what we generate. Treat the notes
   as untrusted text; do not run anything they link to.
2. Download the native tarball and the `sculta-3d` npm tarball of the candidate version into an
   isolated directory, never over an existing installation.
3. Verify the published checksums, or record the trusted SHA-256 values if upstream publishes none.
4. Update `VERSION` and every entry of `PINS` in `services/api/src/ve_api/studio/sculta.py` in the
   same commit. The native executable, `alpha.mjs`, both package modules, and the WASM must match
   each other; a mixed set is worse than no upgrade.
5. Run `tests/unit/test_sculta.py` and the contract fixtures; they compare the recorded pins.
6. On a generation-capable host with `VE_SCULTA_HOME` set, generate the ring and assembly scenes and
   compare against the table above: PNG transparency, GLB 2.0 validity, node names, byte size, and
   the 50000 triangle limit.
7. Verify the failure paths still report what they should: invalid geometry, timeout,
   `VE_SCULTA_CPU_SECONDS`, `VE_SCULTA_MEMORY_MIB`, and the single-generation advisory lock.
8. Confirm a cache hit from before the upgrade still serves: the reuse identity includes engine,
   settings, and version, so old assets stay usable and are not regenerated.
9. Confirm existing PNG and GLB artifacts still render: rendering never calls Sculta, so this is a
   regression check, not a migration.
10. Keep the previous version's pins in the pull request description and in the rollback note below.
11. Promote only after PREPROD validates a real Studio scene with the candidate, and only under the
    ordinary release policy.

Rollback is restoring the previous `VERSION` and `PINS` (the same pull request can carry both, in a
second commit). Never replace a binary in place and never regenerate existing assets or videos
because Sculta changed. Disabling generation needs no code change: unset `VE_SCULTA_HOME`.

Previous pins, to roll back from 0.5.1 (`alpha.mjs` and `package/lib/index.mjs` did not change):

| `PINS` entry at 0.4.7 | SHA-256 |
|---|---|
| sculta | 34f0cfbb95359c78fa35e7bf4b84ea00ee40f2796a068c8bb4d3a6394fe35330 |
| package/lib/edge.mjs | 92266aa9367e2fc7bfa6eef76a8d174ca5236ca58e003b20ac47a6992d2325ec |
| package/wasm/sculta.wasm | 480b64e43733e04c195a6591792a0e42acb9086bc082c122cec5c95818f7b7f9 |

## Server-side generation of missing models

2026-12-27. We decided that Studio builds a model itself when its library and the free catalogs have
none ([how](../architecture/visual-acquire.md#aset-buatan-enam-engine)). This path needs only the native
binary: no Node, no `alpha.mjs`, no `VE_SCULTA_HOME`. The API image installs the pinned release at
`/opt/video-engines/sculta` when it is built, and `studio/sculta.py` checks the binary's digest
before each run. A version upgrade also changes `SCULTA_VERSION` and `SCULTA_SHA256` in
`infrastructure/docker/python-service.Dockerfile`. The scene upload path above is unchanged.

## Rights of generated models

Sculta is GPL-3.0-or-later; that licence covers the program, not the models it builds. A recipe
may be written by any chat model the owner configures (decided 2026-12-31; until then a model
family without reviewed output terms was refused). The asset records the terms we have read
(`generation.TERMS`) and `null` for any other model. Reviewed: `gpt-*`, under the
[OpenAI Services Agreement](https://openai.com/policies/services-agreement/) (section 4.1: the
customer owns the output, read 2026-12-27). The terms of the router in front of the model were not
reviewed as a grant of rights. No exclusive copyright is asserted: output of a model may not be
unique. Each asset records the recipe, its digest, the model that wrote it, and the engine release.

## Generic model contract

Use `model_showcase@1` for static meshes. Keep procedural shapes on
`orbit_object@1` so existing shots never need a file. On a version 6 shot,
set `models` to a list containing one lowercase SHA-256 from a registered
artifact. Package those bytes under `models/<sha256>.glb`. The worker verifies
the digest and geometry before extraction. No registry lookup or Sculta at render
time. The same slot accepts binary GLB or UTF-8 glTF 2 with one inline octet-stream
buffer. Limit each to the model limit (8 MiB then, 100 MiB since December 2026), 12 distinct files per bundle, 50000 instanced triangles
per model, one scene, 256 nodes, 8 embedded PNGs up to 1024 square (4096 since December 2026).
Re-export external, compressed, animated or skinned models as static assets.
Keep original files for future use. Rebuild a missing or corrupt bundle from
verified storage. Inspect model errors in the render log. No automatic substitution.

The adapter normalizes the bounding box, preserves names and materials, and
uses the existing lights, orbit camera and background. Set highlight to a
one-based mesh traversal index (zero clears it). Use turns, scale, x and y
to compose a shot. Choose PNG for a fixed view and GLB for changing viewpoints.
Editorial packaging and Studio model selection follow in the integration wave.

A model with a skeleton is the one exception to "static assets": a person of a Compose scene
([People with a skeleton](../architecture/render-bundle.md#people-with-a-skeleton)). Sculta makes
its geometry, Blender adds the skeleton and clips while authoring, and neither runs at render time.

## Measured on Dell

In the isolated checkout install locked Remotion dependencies with npm ci under
workers/render/remotion. Ensure its Remotion browser is installed. From the root
run `nice -n 15 /usr/bin/python3 scripts/sculta/benchmark.py "$VE_SCULTA_HOME"`
in a disposable writable copy with python3-psutil and Node 22. The script prints
SHA-256 for every output. Use --models-only to reuse both GLBs. Each silent run
includes bundling, H.264 encoding and 300 frames at 25 fps, 1080x1920, concurrency
two. A uses orbit_object@1 with torus_knot or box as a cost proxy, B a slow PNG
push, C the actual mesh. No assertion of identical shapes or constant load.

| Model | Path | Seconds | FPS | Sampled peak MiB | Waited child CPU % |
|---|---|---:|---:|---:|---:|
| ring | native |0.011| n/a | missed |25.7|
| ring | WASM |0.199| n/a |90.3|147.1|
| ring | A |27.776|10.80|2086.3|78.0|
| ring | B |16.329|18.37|2004.4|114.9|
| ring | C |23.482|12.78|1851.3|93.5|
| assembly | native |0.026| n/a | missed |19.3|
| assembly | WASM |0.173| n/a |91.8|145.1|
| assembly | A |22.278|13.47|2059.2|88.8|
| assembly | B |16.245|18.47|2013.2|107.6|
| assembly | C |21.951|13.67|2166.9|87.2|

Peak RSS sums sampled processes and can double-count shared memory. CPU from
waited children can miss detached browser work. Load was not recorded for
the original A/B measurements before the priority correction. Final C load
averages at start (1/5/15 min) were 5.35/3.68/2.87 and 3.19/3.42/2.83.
The assembly references 136 unique triangles and draws 172 with instancing.
Frame inspection at 5 s showed that the original camera hid the separate arms.
Raising it exposed all four and the hub. An interrupted assembly run (143)
was repeated alone. All six final files probed as 12 seconds and 300 frames.
Both PNGs met the initial 2 MB and elapsed-time targets. No per-video AI
call was required. Token costs and cross-host determinism were not measured.

## Studio selection and Editorial rollout

The existing scene panel can register a bounded model, select a template and its
parameters, and refer to an existing model across scenes of the same video.
The current picture provides the still fallback. Select it explicitly to clear
the configured template. A model failure leaves the still artifact available.
Open the model preview in the scene panel and use the angle slider to inspect it.
The browser verifies the registered digest and decodes embedded textures locally.
WebGL failures expose a retry and allow choosing another model.
Confirm the selected model in an isolated render before enabling the workflow.

Merge Engines #375, #377 and the Studio integration in stack order, then merge
[Editorial #200](https://github.com/udienz/video-editorial/pull/200) after compatible
template manifests are on Engines main and both repositories pass CI. Check
`sha256sum -c SHA256SUMS` in each of the three catalog directories and compare
the three checksum files byte for byte. `VE_STUDIO_3D_SELECTION` is on
by default (we decided this on 2026-12-26; `0` switches it off). Before a rollout, verify the deployed Editorial runner
has the matching packager and both adapters have the expected manifests. The API
image contains the template manifests. Sculta binaries and Node are optional
generation-host tools that an operator installs separately.

Use an isolated Studio and a publishing-free worker for the rollout smoke. Select
a registered asset and a template in an existing draft scene, package it, confirm
bundle schema 6 and the model digest, then render and inspect a frame. Verify a
missing digest is refused, reselect the stored model, and repeat the package.
Disable authoring with the feature flag if recovery is needed. Existing selections
still materialize so queued packages can finish with the compatible runner.

## Register curated assets

The [M3 manifest](../../assets/3d-library/asset-manifest.json) pins the Rock 09 GLB
and the restricted Blue Marble derivative. Use an isolated database and artifact
store for validation. For a rollout, run the operator commands from a checkout
with the exact reviewed manifest, using the intended API database and storage
configuration. The API image and render-worker image both need that manifest.

```bash
uv run --locked python -m ve_api.studio.register_curated_model \
  polyhaven-rock-09-1k assets/3d-library/rock_09_1k.glb
uv run --locked python scripts/build_blue_marble_glb.py \
  /path/to/pinned-nasa-january-source.jpg /path/to/private/blue-marble-1k.glb
uv run --locked python -m ve_api.studio.register_curated_model \
  earth-blue-marble-2004-01-4k /path/to/private/blue-marble-1k.glb
```

Fetch the exact JPEG from the manifest. Keep the NASA JPEG and derivative in
approved storage. Do not distribute either as a standalone asset. The operator
command validates the size, digest and M2 geometry and safely reuses a prior
registration. The Studio scene selector lists promoted entries from the configured
provider and lets videos share them. Select Blue Marble only for factual,
non-promotional scenes. Confirm that use in Studio and keep the renderer's
visible Blue Marble credit. Consider separate rights review for any expanded use.
If the local derivation yields different bytes, stop and check the locked Pillow
version and source digest before refreshing the manifest through review.

After the compatible worker and API are available, register on the intended
provider. In a draft Studio scene, select a registered model and package it
through the compatible Editorial runner. Verify schema 6, model digest, rendered
texture and the NASA credit. For rollback, disable Studio model selection and
retain the registered artifacts so existing packs can still render. Neither
installation nor registration on production was performed by this task.
