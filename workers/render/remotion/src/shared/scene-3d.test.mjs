// The pin on the scene semantics both renderers share.
//
// `scene-3d.golden.json` was recorded from the four modules this file replaces
// (`three/compose/state.ts`, `three/compose2/parts.ts`, `three/compose/figure.ts`,
// `three/common/camera.ts`) over the golden compose fixtures in
// `workers/render/local/fixtures/compose2`: six scenes — compose@1 primitives, compose@2
// character and science sprites, 2.5D layers, a 3D assembly — at five moments each, plus every
// figure body and action, every easing and four cameras. It carries its own inputs, so it needs
// nothing else to run. Regenerate only with the script that made it:
//
//   python3 workers/render/local/fixtures/compose2/make_plan.py --out /tmp/e2plan
//   node workers/render/remotion/src/shared/scene-3d-golden.mjs --legacy /tmp/e2plan/plan.json \
//     > workers/render/remotion/src/shared/scene-3d.golden.json
//
// A difference here is a picture difference in *both* renderers: Remotion and the HyperFrames page
// import this module, so they cannot drift apart, only together. That is the point of the pin.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import { clipSecondsAt,
  actionAt, figurePose, partTransforms, poseAt, sceneStateAt, trackValue,
} from "./scene-3d.js";

const golden = JSON.parse(readFileSync(new URL("./scene-3d.golden.json", import.meta.url), "utf8"));

const round = (v) => (typeof v === "number" ? Number(v.toFixed(12)) : v);
const roundAll = (value) =>
  Array.isArray(value)
    ? value.map(roundAll)
    : value && typeof value === "object"
      ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, roundAll(v)]))
      : round(value);

const fractions = [0, 0.25, 0.5, 0.75, 1];
const palette = {primary: "#356d8c", secondary: "#b8543f", skin: "#f0c9a4"};

test("the scenes of the compose fixtures still draw the same objects", () => {
  for (const expected of golden.scenes) {
    const {params, cues, frames, shotFrames, fps} = expected;
    const duration = (shotFrames / fps) * 1000;
    const states = fractions
      .map((f) => Math.max(0, Math.round((frames - 1) * f)))
      .map((frame) => {
        const ms = (frame / fps) * 1000;
        const map = sceneStateAt(params, ms, cues, duration);
        return {
          frame,
          ms: round(ms),
          objects: Object.fromEntries(
            [...map].map(([id, state]) => [
              id,
              {
                matrix: state.matrix.elements.map(round),
                color: state.color,
                opacity: round(state.opacity),
                bend: roundAll(state.bend),
                action: state.action
                  ? {name: state.action.name, seconds: round(state.action.seconds)}
                  : null,
              },
            ]),
          ),
          actions: params.objects.map(
            (object) => actionAt(params.motions, object.id, ms, cues, duration) ?? null,
          ),
        };
      });
    assert.deepEqual(states, expected.states, `${expected.id} changed`);
    const characters = params.objects
      .filter((object) => object.kind === "character")
      .map((character) => ({
        id: character.id,
        at: [0, 0.35, 0.7, 1].map((progress) =>
          (character.actions
            ? Object.keys(character.actions).map((action) => ({
                action,
                progress,
                transforms: roundAll([...partTransforms(character, action, progress)]),
              }))
            : []
          ).flat(),
        ),
      }));
    assert.deepEqual(characters, expected.characters, `${expected.id} character parts changed`);
  }
});

test("every easing of a track is the same curve", () => {
  const track = {property: "rotation", keys: [{t: 0, value: 0}, {t: 0.6, value: 40}, {t: 1, value: 0}]};
  const at = [0, 0.3, 0.6, 0.8, 1];
  for (const ease of ["linear", "smooth", "in", "out"]) {
    assert.deepEqual(
      at.map((p) => round(trackValue({...track, ease}, p))),
      golden.tracks[ease],
      `${ease} changed`,
    );
  }
});

test("the figure vocabulary is the same for every body and action", () => {
  assert.equal(golden.figures.length, 3 * 11 * 2);
  for (const expected of golden.figures) {
    const face = expected.action === "talk";
    const accessory = expected.action === "wave" ? "hat" : "none";
    assert.deepEqual(
      JSON.parse(
        JSON.stringify(
          roundAll(figurePose(expected.body, palette, face, accessory, expected.action, expected.seconds)),
        ),
      ),
      expected.parts,
      `${expected.body}/${expected.action} at ${expected.seconds}s changed`,
    );
  }
});

test("a camera reaches the same pose, movement by movement", () => {
  const cameras = {
    orbit: {move: "orbit", from: {angle: 0, dist: 8, height: 1, target: [0, 0, 0], fov: 32},
      to: {angle: 1.2, dist: 5, height: 2.4, target: [0, 0.5, 0], fov: 40}, ease: "smooth"},
    dolly: {move: "dolly", from: {pos: [0, 0, 12], target: [0, 0, 0]}, to: {pos: [0, 0, 4], target: [0, 0, 0]}},
    fly: {move: "fly", from: {pos: [6, 3, 6], target: [0, 0, 0], fov: 45}, to: {pos: [-2, 1, 9], target: [0, 1, 0]}, ease: "linear"},
    static: {move: "static", from: {pos: [0, 0, 8], target: [0, 0, 0]}},
  };
  const fallback = {move: "static", from: {pos: [0, 0, 12], target: [0, 0, 0], fov: 45}};
  for (const expected of golden.poses) {
    const at = [0, 0.25, 0.5, 0.75, 1].map((t) =>
      roundAll(poseAt(cameras[expected.move], fallback, t)),
    );
    assert.deepEqual(at, expected.at, `${expected.move} changed`);
  }
});

test("a clip plays only while its words are spoken, and holds its pose around them", () => {
    const motions = [
        { type: "clip", target: "pump", from: 0, to: 0.5, t: [0.2, 0.4], ease: "linear" },
        { type: "clip", target: "pump", from: 0.5, to: 1, t: [0.6, 0.8], ease: "linear" },
    ];
    const at = (ms) => clipSecondsAt(motions, "pump", ms, [], 10000, 4);
    assert.deepEqual([0, 2000, 3000, 4000, 5000, 7000, 9999].map(at), [0, 0, 1, 2, 2, 3, 4]);
    // Its own pace, for as long as the words last.
    const free = [{ type: "clip", target: "pump", t: [0.2, 0.4] }];
    assert.equal(clipSecondsAt(free, "pump", 3500, [], 10000, 4), 1.5);
    assert.equal(clipSecondsAt(free, "pump", 9000, [], 10000, 4), 2);
    // A model nobody choreographed loops from the start of the shot, as before.
    assert.equal(clipSecondsAt([], "pump", 9000, [], 10000, 4), 9);
});
