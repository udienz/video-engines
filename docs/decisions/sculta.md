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
curl -fsSLo native.tgz https://github.com/wrong-nebula/sculta/releases/download/v0.4.7/sculta-linux-x86_64-musl.tar.gz
curl -fsSLo web.tgz https://registry.npmjs.org/sculta-3d/-/sculta-3d-0.4.7.tgz
echo '6372c368ff2fd2c5525d400ef1746ea8765617c0c0f701809933027d6d107f29  native.tgz' | sha256sum -c -
echo '744818bc9810506e7c927c5ad13334487f1e2126feb632444087bd514ca38ce7  web.tgz' | sha256sum -c -
tar xzf native.tgz sculta
tar xzf web.tgz
./sculta --version
./sculta eval --no-fs --strict --scene --out x.glb --render x.png --size 1080 --view iso - < ring.sculta
node alpha.mjs < ring.sculta
sha256sum x.glb alpha.png
cd -
```

## Gates

- G1 and G4 pass. Static Linux 0.4.7, CPU only. Piping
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
- G6 conditional. [Pinned source and license](https://github.com/wrong-nebula/sculta/blob/72f85d57e766fcaab7cf7d23e638c77cd653566a/LICENSE)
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
| ring GLB |19476|1024|38d07fefd02dfff3dc8603e764677afa89d137c3e25b83fa97890497041b5cd6|
| ring PNG |604509| |95d20a6fde485a9e1376caa3b0d22c1ade5ee7e4873262060d1af2e408066bd3|
| assembly GLB |6752|136|eace20731d413253d983dac200366974d5199e432026bc67f4d8f17d00563c88|
| assembly PNG |79398| |c19cec3e8a5cd27f699b3e47eb1755b5758043b72e27ec3d8e4d8d7b183a5e5f|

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
