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
