// Run: node --test renderers/shared/frame-state.test.mjs
// frame-state.js is shared with the browser renderers, so it has no package.json of its own; load it as a module here.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const source = readFileSync(fileURLToPath(new URL("./frame-state.js", import.meta.url)), "utf8");
const { frameState } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

const words = [{ word: "a", start: 0, end: 5, chunk: 0 }, { word: "b", start: 6, end: 9, chunk: 0 }];
const plain = { id: "S1", start_frame: 0, frames: 20, screen_text: "t", images: ["x.svg", "y.svg"], words };
const shot = { id: "S2-1", from: 4, frames: 10, mode: "3d", template: "orbit_object@1", params: {}, camera: { move: "static" }, seed: 0, area: "full", emphasis_at: [] };
const withShot = { id: "S2", start_frame: 20, frames: 20, screen_text: "u", images: [], words, shots: [shot] };
const plan = { scenes: [plain, withShot] };

test("a scene without shots gives the old result and no 3D entry", () => {
  const s = frameState(plan, 5);
  assert.equal(s.three, null);
  assert.equal(s.images.length, 2);
  assert.equal(s.headline, "t");
});

test("the 3D entry covers exactly the frames of the shot, counted from the scene start", () => {
  assert.equal(frameState(plan, 20 + 3).three, null);
  const first = frameState(plan, 20 + 4).three;
  assert.equal(first.local, 0);
  assert.equal(first.progress, 0);
  assert.equal(first.template, "orbit_object@1");
  assert.equal(frameState(plan, 20 + 13).three.progress, 1);
  assert.equal(frameState(plan, 20 + 14).three, null);
});

test("a scene with no pictures does not divide by zero", () => {
  const s = frameState(plan, 20 + 1);
  assert.deepEqual(s.images, []);
  assert.equal(s.headline, "u");
});

test("same plan and frame always give the same state", () => {
  assert.deepEqual(frameState(plan, 27), frameState(plan, 27));
});

test("caption highlight follows meaningful timed words and fades between keywords", () => {
  const captionPlan = { scenes: [{
    id: "S1", start_frame: 0, frames: 20, screen_text: "",
    images: [],
    words: [
      { word: "The", start: 0, end: 5, chunk: 0 },
      { word: "bright", start: 5, end: 10, chunk: 0 },
      { word: "rainbow", start: 10, end: 15, chunk: 0 },
      { word: "is", start: 15, end: 17, chunk: 0 },
      { word: "beautiful", start: 17, end: 20, chunk: 0 },
    ],
  }] };

  const first = frameState(captionPlan, 1).captions;
  assert.equal(first.find((word) => word.keyword)?.word, "bright");
  assert.equal(first.find((word) => word.keyword)?.highlightOpacity, 0);

  const transition = frameState(captionPlan, 10).captions;
  assert.equal(transition.find((word) => word.keyword)?.word, "rainbow");
  assert.equal(transition.find((word) => word.keyword)?.highlightOpacity, 0);
  assert.equal(transition.find((word) => word.outgoing)?.word, "bright");
  assert.ok(transition.find((word) => word.outgoing)?.highlightOpacity > 0);
});
