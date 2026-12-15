// Run from this folder: node --test src/three/three.test.mjs
// Checks the template manifests, the parameter rules, the camera, and that no template reads a clock or random source.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { resolveParams } from "./common/params.ts";
import { poseAt } from "./common/camera.ts";
import { itemAt, MAX_RADIUS } from "./templates/phyllotaxis/layout.ts";
import { earthPosition, ORBIT_RADIUS, SIGNAL_ARRIVAL, signalRadius } from "./templates/solar_system/state.ts";

const here = path.dirname(fileURLToPath(import.meta.url));
const templatesDir = path.join(here, "templates");
const manifests = readdirSync(templatesDir)
  .filter((d) => statSync(path.join(templatesDir, d)).isDirectory())
  .map((d) => ({ dir: d, manifest: JSON.parse(readFileSync(path.join(templatesDir, d, "template.json"), "utf8")) }));

test("there are manifests and each folder name is the template id", () => {
  assert.ok(manifests.length >= 2);
  for (const { dir, manifest } of manifests) assert.equal(manifest.id, dir);
});

test("every manifest is deterministic, has a camera, and its defaults pass its own rules", () => {
  for (const { manifest } of manifests) {
    assert.equal(manifest.deterministic, true, manifest.id);
    assert.ok(manifest.camera?.from, `${manifest.id} has no default camera`);
    assert.ok(manifest.min_ms < manifest.max_ms, manifest.id);
    assert.doesNotThrow(() => resolveParams(manifest, {}), manifest.id);
  }
});

const exploded = manifests.find((m) => m.dir === "exploded_assembly").manifest;

test("defaults fill missing parameters", () => {
  assert.deepEqual(resolveParams(exploded, { parts: 4 }), { parts: 4, spread: 0.7, color: "amber", background: "night" });
});

test("unknown, out-of-range, wrong-type and non-integer parameters are refused", () => {
  assert.throws(() => resolveParams(exploded, { nope: 1 }), /unknown parameter/);
  assert.throws(() => resolveParams(exploded, { parts: 99 }), /from 2 to 12/);
  assert.throws(() => resolveParams(exploded, { parts: 2.5 }), /integer/);
  assert.throws(() => resolveParams(exploded, { spread: "wide" }), /number/);
  assert.throws(() => resolveParams(exploded, { color: "pink" }), /one of/);
});

test("the camera is a pure function of progress and falls back to the template camera", () => {
  const fallback = exploded.camera;
  assert.deepEqual(poseAt({ move: "static" }, fallback, 0.4), poseAt(undefined, fallback, 0.4));
  assert.deepEqual(poseAt(undefined, fallback, 0.4), poseAt(undefined, fallback, 0.4));
  const start = poseAt(undefined, fallback, 0);
  const end = poseAt(undefined, fallback, 1);
  assert.notDeepEqual(start.pos, end.pos);
  const own = poseAt({ move: "dolly", from: { pos: [0, 0, 10] }, to: { pos: [0, 0, 6] }, ease: "linear" }, fallback, 0.5);
  assert.deepEqual(own.pos, [0, 0, 8]);
});

test("render captions preserve their words and highlight meaningful keywords by progress", async () => {
  const source = readFileSync(new URL("../../../hyperframes/scene-state.js", import.meta.url), "utf8");
  const { captionAt } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
  const phrase = "The bright rainbow returns after rain";
  const early = captionAt(phrase, 0.2);
  const later = captionAt(phrase, 0.42);

  assert.equal(early.map((word) => word.word).join(" "), phrase);
  assert.equal(early.find((word) => word.keyword)?.word, "bright");
  assert.equal(later.find((word) => word.keyword)?.word, "rainbow");
  assert.ok(later.find((word) => word.keyword)?.highlightOpacity > 0);
});

test("templates never read a clock, a random source, or the live render loop", () => {
  const banned = /Math\.random|Date\.now|performance\.now|useFrame|requestAnimationFrame/;
  const walk = (dir) => readdirSync(dir).flatMap((f) => {
    const p = path.join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
  for (const file of walk(here).filter((f) => /\.(ts|tsx)$/.test(f))) {
    const code = readFileSync(file, "utf8").replace(/\/\/.*$/gm, "").replace(/\/\*[\s\S]*?\*\//g, "");
    assert.ok(!banned.test(code), `${path.relative(here, file)} uses a banned call`);
  }
});

test("manifests match SHA256SUMS (canonical copy lives in video-editorial templates/scene-3d)", () => {
  const sums = readFileSync(path.join(templatesDir, "SHA256SUMS"), "utf8").trim().split("\n");
  assert.equal(sums.length, manifests.length);
  for (const line of sums) {
    const [hash, file] = line.split(/\s+/);
    const actual = createHash("sha256").update(readFileSync(path.join(templatesDir, file))).digest("hex");
    assert.equal(actual, hash, file);
  }
});

test("phyllotaxis: item n sits at n * angle and radius c * sqrt(n), and the outermost item reaches the maximum radius", () => {
  const count = 100;
  const first = itemAt(1, count, 137.5, "all", 0);
  assert.ok(Math.abs(first.theta - (137.5 * Math.PI) / 180) < 1e-12);
  assert.ok(Math.abs(first.radius - MAX_RADIUS * Math.sqrt(1 / count)) < 1e-12);
  const last = itemAt(count, count, 137.5, "all", 0);
  assert.ok(Math.abs(last.radius - MAX_RADIUS) < 1e-12);
  assert.ok(Math.abs(Math.hypot(last.x, last.z) - last.radius) < 1e-9);
  // two steps of 137.5 degrees apart, as angles on the circle
  const a = itemAt(2, count, 137.5, "all", 0).theta;
  const b = itemAt(3, count, 137.5, "all", 0).theta;
  assert.ok(Math.abs(b - a - (137.5 * Math.PI) / 180) < 1e-12);
});

test("phyllotaxis: sequential reveal shows items in order; all shows every item at once; same input gives the same output", () => {
  const count = 50;
  assert.equal(itemAt(1, count, 137.5, "sequential", 0).shown, 0);
  assert.equal(itemAt(count, count, 137.5, "sequential", 0.5).shown, 0);
  assert.equal(itemAt(1, count, 137.5, "sequential", 1).shown, 1);
  assert.equal(itemAt(count, count, 137.5, "sequential", 1).shown, 1);
  let last = 1;
  for (let n = 1; n <= count; n++) {
    const s = itemAt(n, count, 137.5, "sequential", 0.4).shown;
    assert.ok(s <= last + 1e-12, `item ${n} must not appear before item ${n - 1}`);
    last = s;
  }
  assert.equal(itemAt(count, count, 137.5, "all", 0).shown, 1);
  assert.deepEqual(itemAt(7, count, 90, "sequential", 0.3), itemAt(7, count, 90, "sequential", 0.3));
});

test("phyllotaxis: 137.5 degrees and 90 degrees lay the items out differently", () => {
  const gap = (angle) => {
    // smallest distance from item 30 to any other item among the first 60: a golden angle spreads items, 90 degrees stacks them in four arms
    const p = itemAt(30, 60, angle, "all", 0);
    let best = Infinity;
    for (let n = 1; n <= 60; n++) {
      if (n === 30) continue;
      const q = itemAt(n, 60, angle, "all", 0);
      best = Math.min(best, Math.hypot(p.x - q.x, p.z - q.z));
    }
    return best;
  };
  assert.ok(gap(137.5) > gap(90) * 1.2, `${gap(137.5)} vs ${gap(90)}`);
});

test("solar system: schema bounds phases and orbit turns", () => {
  const solar = manifests.find((m) => m.dir === "solar_system").manifest;
  assert.deepEqual(resolveParams(solar, { phase: "signal", turns: 1 }), { phase: "signal", turns: 1, background: "night" });
  assert.throws(() => resolveParams(solar, { phase: "teleport" }), /must be one of/);
  assert.throws(() => resolveParams(solar, { turns: 3 }), /from 0.25 to 2/);
});

test("solar system: the signal travels outward while Earth orbits, then Earth follows a tangent", () => {
  const before = earthPosition("signal", SIGNAL_ARRIVAL * 0.8, 0.75);
  const expected = earthPosition("orbit", SIGNAL_ARRIVAL * 0.8, 0.75);
  assert.deepEqual(before, expected);
  assert.equal(signalRadius(0), 0);
  assert.equal(signalRadius(SIGNAL_ARRIVAL), ORBIT_RADIUS);

  const a = earthPosition("signal", SIGNAL_ARRIVAL + 0.04, 0.75);
  const b = earthPosition("signal", SIGNAL_ARRIVAL + 0.08, 0.75);
  const c = earthPosition("signal", SIGNAL_ARRIVAL + 0.12, 0.75);
  const ab = [b[0] - a[0], b[2] - a[2]];
  const bc = [c[0] - b[0], c[2] - b[2]];
  assert.ok(Math.abs(ab[0] * bc[1] - ab[1] * bc[0]) < 1e-10, "post-arrival path is straight");
  assert.deepEqual(a, earthPosition("signal", SIGNAL_ARRIVAL + 0.04, 0.75));
});
