// Run from this folder: node --test src/three/three.test.mjs
// Checks the template manifests, the parameter rules, the camera, and that no template reads a clock or random source.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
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

test("versioned animation components match their prototype checksums", () => {
  const prototypeDir = path.resolve(here, "../prototype");
  const lines = readFileSync(path.join(prototypeDir, "SHA256SUMS"), "utf8").trim().split("\n");
  assert.deepEqual(lines.map((line) => line.split(/\s+/)[1]), [
    "ChaseBundle.tsx", "ChaseScene.tsx", "SceneDeck.tsx", "Toba.tsx",
    "../three/templates/compose/template.json",
    "../three/compose/ComposeScene.tsx", "../three/compose/figure.ts", "../three/compose/state.ts",
    "../three/compose2/parts.ts", "../three/compose2/texture.ts", "../shared/scene-3d.js",
    "../shared/scene-deck.js", "../shared/scene-story.js",
    "../shared/scene-3d-catalogue.js",
    "../three/compose/Person.tsx", "../shared/scene-3d-rig.js",
    "../shared/scene-3d-stage.js",
  ]);
  for (const line of lines) {
    const [hash, file] = line.split(/\s+/);
    const actual = createHash("sha256").update(readFileSync(path.join(prototypeDir, file))).digest("hex");
    assert.equal(actual, hash, file);
  }
});

test("scene-deck label tween moves once with its parent group", () => {
  const source = readFileSync(path.join(here, "../prototype/SceneDeck.tsx"), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  const require = createRequire(import.meta.url);
  const mockedRequire = (name) => name === "remotion"
    ? {
      AbsoluteFill: ({ children, ...props }) => React.createElement("div", props, children),
      interpolate: (value, input, output) => output[0] + (value - input[0]) / (input[1] - input[0]) * (output[1] - output[0]),
      useCurrentFrame: () => 10,
    }
    : require(name);
  new Function("require", "exports", compiled)(mockedRequire, exports);
  const markup = renderToStaticMarkup(React.createElement(exports.SceneDeck, {
    plan: {
      background: "#ffffff",
      camera: { move: "static" },
      elements: [{
        id: "moving-label", type: "label", x: 10, y: 20, width: 100, height: 30,
        fill: "#000000", text: "Label",
        tween: { property: "x", from: 100, to: 200, from_sentence: 0, to_sentence: 1 },
      }],
    },
    cues: [{ start: 0, frames: 20 }, { start: 20, frames: 20 }],
    frames: 30,
  }));
  assert.match(markup, /<text x="10" y="20"/);
  assert.match(markup, /translate\(150 20\).*translate\(-10 -20\)/);

  const parallaxMarkup = renderToStaticMarkup(React.createElement(exports.SceneDeck, {
    plan: {
      background: "#ffffff",
      camera: { move: "pan-right" },
      elements: [
        {
          id: "background", type: "rect", x: 0, y: 0, width: 360, height: 640,
          fill: "#ffffff", depth: 0,
        },
        {
          id: "foreground", type: "rect", x: 10, y: 20, width: 100, height: 30,
          fill: "#000000", depth: 1,
        },
      ],
    },
    cues: [],
    frames: 30,
  }));
  assert.match(parallaxMarkup, /translate\(0 0\) translate\(180 320\) scale\(1\)/);
  assert.match(parallaxMarkup, /translate\(-3\.724137931034482 0\)/);
  assert.match(parallaxMarkup, /<\/defs><g><g opacity=/);
});

test("scene-deck renders stories with three or five sentence cues", () => {
  const source = readFileSync(path.join(here, "../prototype/ChaseBundle.tsx"), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  const wrapper = ({ children }) => React.createElement(React.Fragment, null, children);
  const series = Object.assign(wrapper, { Sequence: wrapper });
  let component;
  const require = createRequire(import.meta.url);
  const mockedRequire = (name) => {
    if (name === "remotion") {
      return {
        AbsoluteFill: wrapper,
        Audio: () => null,
        Composition: () => null,
        interpolate: (_frame, input, output) => {
          assert.equal(input.length, output.length, "Remotion interpolation ranges must match");
          return output[0];
        },
        registerRoot: (root) => { component = root().props.component; },
        Sequence: wrapper,
        Series: series,
        staticFile: (file) => file,
        useCurrentFrame: () => 0,
        useVideoConfig: () => ({ width: 1080, height: 1920, fps: 30 }),
      };
    }
    if (name === "../three/compose/ComposeScene") return { ComposeScene: () => null };
    if (name === "./ChaseScene") return { Chase: () => null };
    if (name === "./SceneDeck") return { SceneDeck: () => null };
    if (name === "./Toba") return { Toba: () => null };
    if (name === "../Caption") return { Caption: () => null };
    if (name === "../../../shared/frame-state.js") return { captionWordsAt: () => [] };
    return require(name);
  };
  new Function("require", "exports", compiled)(mockedRequire, exports);

  for (const sentenceCount of [3, 5]) {
    const cues = Array.from({ length: sentenceCount }, (_, index) => ({
      text: `Sentence ${index + 1}`,
      start: index * 10,
      frames: 10,
    }));
    const scene = {
      frames: sentenceCount * 10,
      audio: "audio.wav",
      shots: [{ template: "scene-deck@1", params: {} }],
      cues,
    };
    assert.doesNotThrow(() => renderToStaticMarkup(
      React.createElement(component, { scenes: [scene], renderScale: 1 }),
    ), `${sentenceCount} sentence cues`);
  }
});

test("dynamic caption markup uses a transparent per-line scrim, two-line cap, and contrasting keyword pill", () => {
  const source = readFileSync(path.join(here, "../Caption.tsx"), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  const require = createRequire(import.meta.url);
  new Function("require", "exports", compiled)((name) => name === "react" ? { __esModule: true, default: React } : require(name), exports);
  const markup = renderToStaticMarkup(React.createElement(exports.Caption, {
    words: [
      { word: "Light", keyword: false },
      { word: "bright", keyword: true, highlightOpacity: 0.25 },
      { word: "rainbow", keyword: true, highlightOpacity: 1 },
      { word: "over", keyword: false },
      { word: "dark", keyword: false },
      { word: "clouds", keyword: false },
    ],
  }));

  assert.match(markup, /background-color:rgba\(8,14,26,\.82\)/);
  assert.match(markup, /max-height:2\.56em/);
  assert.match(markup, /color:#ffffff;background-color:rgba\(250,204,21,0\.25\)/);
  assert.match(markup, /background-color:rgba\(250,204,21,1\)/);
  assert.match(markup, /color:#191919;background-color:rgba\(250,204,21,1\)/);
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

test("compose: bends, followers, damping and figure poses are driven by scene data", async () => {
  const { bendAt, sceneStateAt } = await import("./compose/state.ts");
  const { figurePose } = await import("./compose/figure.ts");
  const fixtures = path.resolve(here, "../../../../../../tests/contract/fixtures/compose-scene/valid");
  const scene = (name) => {
    const source = JSON.parse(readFileSync(path.join(fixtures, name + ".json"), "utf8"));
    source.objects = source.objects.map((o) => ({
      position: [0, 0, 0], rotation: [0, 0, 0], scale: 1, opacity: 1, ...o,
    }));
    source.motions = source.motions.map((m) => ({
      phase_deg: 0, damping: 0, ease: "linear", speed: 1, ...m,
    }));
    return source;
  };
  const s2 = scene("s2");
  const wind = sceneStateAt(s2, 1000, [], 8000).get("tower");
  assert.ok(bendAt(wind.bend, 1)[0] > .5);
  assert.ok(Math.abs(bendAt(wind.bend, 0)[0]) < .01);

  const s5 = scene("s5");
  const pendulum = (ms) => sceneStateAt(s5, ms, [], 8000).get("pendulum").matrix.elements[1];
  assert.ok(pendulum(750) > 0 && pendulum(2250) < 0);
  assert.ok(pendulum(6750) < pendulum(750));
  const mass = sceneStateAt(s5, 750, [], 8000).get("mass");
  assert.notEqual(mass.matrix.elements[12], 0);

  const s6 = scene("s6");
  const towers = sceneStateAt(s6, 1000, [], 8000);
  const a = bendAt(towers.get("tower_a").bend, 1)[0];
  const b = bendAt(towers.get("tower_b").bend, 1)[0];
  assert.ok(a > b && b > 0);
  assert.deepEqual(towers, sceneStateAt(s6, 1000, [], 8000));
  const palette = { primary: "#333333", secondary: "#222222", skin: "#111111" };
  const legs = figurePose("quadruped", palette, false, "none", "walk", 0.25)
    .filter((part) => part.kind === "rod");
  assert.ok(legs[0].to[0] > legs[1].to[0] || legs[0].to[0] < legs[1].to[0]);
  assert.ok((legs[0].to[0] - legs[1].to[0]) * (legs[2].to[0] - legs[3].to[0]) < 0);

  // One scene semantics for every project: the two copies of the compose modules and the shared
  // evaluator they re-export must be byte-identical, or a template drifts from the page.
  for (const [local, shared] of [
    ["compose", "../../../../remotion/src/three/compose"],
    ["compose2", "../../../../remotion/src/three/compose2"],
    ["common", "../../../../remotion/src/three/common"],
    ["../shared", "../../../../remotion/src/shared"],
  ]) {
    for (const file of readdirSync(path.join(here, local))) {
      if (!file.endsWith(".ts") && !file.endsWith(".js")) continue;
      assert.deepEqual(readFileSync(path.join(here, local, file)),
        readFileSync(path.resolve(here, shared, file)), file);
    }
  }
});

test("compose@2: a character plays its named tracks on the frame clock", async () => {
  const { actionAt, partTransforms, trackValue } = await import("./compose2/parts.ts");
  const character = {
    id: "hero",
    parts: [
      { id: "body", image: "a".repeat(64), size: [2, 3] },
      { id: "arm", parent: "body", image: "b".repeat(64), size: [1, 1], position: [1, 0] },
    ],
    actions: { wave: { arm: { property: "rotation", keys: [{ t: 0, value: 0 }, { t: 1, value: 90 }], ease: "smooth" } } },
  };
  const motions = [{ type: "action", target: "hero", action: "wave", sentences: [0, 1] }];
  const cues = [{ start: 0, end: 1000 }];
  assert.equal(actionAt(motions, "hero", 1500, cues, 1000), undefined, "an action stops at its window");
  const playing = actionAt(motions, "hero", 500, cues, 1000);
  assert.equal(playing.name, "wave");
  assert.equal(playing.progress, 0.5);
  const arm = partTransforms(character, playing.name, playing.progress).get("arm");
  assert.equal(arm.position[0], 1, "a part keeps its declared position");
  assert.ok(arm.rotation > 44 && arm.rotation < 46, "the eased track moves the part");
  assert.equal(partTransforms(character, "wave", 0).get("arm").rotation, 0);
  assert.equal(partTransforms(character, "wave", 1).get("arm").rotation, 90);
  assert.equal(trackValue({ property: "scale", keys: [{ t: 0, value: 1 }, { t: 1, value: 2 }] }, 2), 2);
  assert.deepEqual(partTransforms(character, undefined, 0.5).get("arm").rotation, 0);
  for (const file of readdirSync(path.join(here, "compose2"))) {
    assert.deepEqual(readFileSync(path.join(here, "compose2", file)),
      readFileSync(path.resolve(here, "../../../../remotion/src/three/compose2", file)));
  }
});
