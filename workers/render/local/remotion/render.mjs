// Render each scene of plan.json to its own video-only MP4, skipping scenes whose
// cached shot (named by the scene hash) already exists. Serial, so one render at a time.
// Usage: node render.mjs PLAN.json SHOTS_DIR [--browser PATH] [--concurrency N] [--only S1,S2] [--gl angle|swangle|swiftshader|egl]
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const [planPath, shotsDir, ...rest] = process.argv.slice(2);
const opt = (name, fallback) => (rest.includes(name) ? rest[rest.indexOf(name) + 1] : fallback);
const here = path.dirname(fileURLToPath(import.meta.url));
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const has3d = plan.scenes.some((s) => s.shots?.length);
// 3D shots need software WebGL (swangle) in the headless Chrome used here: "angle" fails to create a WebGL context.
const gl = opt("--gl", has3d ? "swangle" : "angle");
const only = opt("--only", "") ? opt("--only", "").split(",") : null;
mkdirSync(shotsDir, { recursive: true });

const todo = plan.scenes.filter((s) => (!only || only.includes(s.id)) && !existsSync(path.join(shotsDir, `${s.id}-${s.hash}.mp4`)));
console.log(`remotion: ${todo.length} scene(s) to render, the rest are cached`);
if (todo.length) {
  const serveUrl = await bundle({ entryPoint: path.join(here, "src/index.ts"), publicDir: path.dirname(path.resolve(planPath)) });
  const inputProps = { plan };
  const browserExecutable = opt("--browser", null);
  const composition = await selectComposition({ serveUrl, id: "Main", inputProps, browserExecutable });
  for (const s of todo) {
    const outputLocation = path.join(shotsDir, `${s.id}-${s.hash}.mp4`);
    const started = Date.now();
    await renderMedia({
      composition, serveUrl, inputProps, outputLocation, browserExecutable,
      codec: "h264", pixelFormat: "yuv420p", colorSpace: "bt709", muted: true,
      frameRange: [s.start_frame, s.start_frame + s.frames - 1],
      concurrency: Number(opt("--concurrency", 2)),
      chromiumOptions: { gl: gl },
      logLevel: "error",
    });
    console.log(`remotion: ${s.id} ${s.frames} frames in ${((Date.now() - started) / 1000).toFixed(1)} s`);
  }
}
