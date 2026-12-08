# Render in Docker

Runs the HyperFrames and Remotion shot renderers in a container, so the host needs only Docker (no Node, no Chromium).

```bash
workers/render/local/docker/run.sh hyperframes|remotion PLAN.json SHOTS_DIR [--only S1,S2]
```

The arguments are those of `hyperframes/render_shots.py` and `remotion/render.mjs`. `render.py` of `/video render` uses this script when `VE_RENDER_DOCKER=1` is set.

- **Image:** `ve-render:<hash>`, built on first use and rebuilt when the renderer sources change (about 2 to 3 minutes, 2.9 GB). The hash includes the uid/gid, because the container runs as the caller so output files belong to them. Old images are not removed; `docker image prune` or `docker rmi` them.
- **Offline:** `--network none`. Both browsers, `hyperframes@0.10.11`, and the Remotion dependencies are baked in at build time (the build needs network).
- **Limits:** `VE_RENDER_CPUS` (default 4), `VE_RENDER_MEMORY` (default 8g), `VE_RENDER_SHM` (default 1g).
- **Mounts:** the plan folder and the shots folder, at the same absolute paths as on the host. Nothing else of the host is visible.
- **Fonts:** the scene look asks for `DejaVu Sans` (`shared/frame-state.js`), so the image installs it. Without it text falls back to Arial and the frames differ.

Checked 2026-12-08 on dell-5070-1 (6 cores) with `DEL-LIGHT-001-001` r1.2 (1080x1920, 30 fps): both engines gave frames bit-identical to the earlier host renders (ffmpeg PSNR `inf`) for S1 and S2. HyperFrames took 83 s for 144 frames and 82 s for 186 frames; Remotion took 5.6 s and 6.9 s with the same limits. Not measured: scenes with 3D or WebGL, a full video, running next to a busy host.
