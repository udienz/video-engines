// Records what `prototype/ChaseScene.tsx` and `prototype/Toba.tsx` put on screen, so the port the
// HyperFrames page draws from (`shared/scene-story.js`, `shared/scene-story-build.js`) can be checked
// against the components this branch replaces rather than against a reading of them.
//
// It runs the two components the way `three.test.mjs` runs `SceneDeck`: typescript transpiles the
// TSX, `remotion` and `@remotion/three` are mocked, and the result is rendered to static markup. The
// landscape is three.js elements, not markup, so it is recorded as a plain tree of element names and
// props instead. Effects do not run in a static render, which is why the tracking camera is not in
// the landscape tree: its rule is checked in `scene-story.test.mjs` against the formula.
//
// Usage: node scene-story-golden.mjs > scene-story.golden.json
import {createRequire} from "node:module";
import {readFileSync} from "node:fs";
import ts from "typescript";
import React from "react";
import {renderToStaticMarkup} from "react-dom/server";

const require = createRequire(import.meta.url);
const here = new URL("./", import.meta.url);

const load = (file) => {
    const source = readFileSync(new URL(file, here), "utf8");
    // The target matters: downleveled to ES5, `for (const [i, cue] of cues.entries())` compiles to a
    // loop over `iterator.length`, which never runs, and the recorded pose would lose its phase.
    const compiled = ts.transpileModule(source, {
        compilerOptions: {
            target: ts.ScriptTarget.ESNext,
            module: ts.ModuleKind.CommonJS,
            jsx: ts.JsxEmit.ReactJSX,
        },
    }).outputText;
    const exports = {};
    const mocked = (name) => {
        if (name === "remotion") {
            return {
                AbsoluteFill: ({children, ...props}) => React.createElement("div", props, children),
                cancelRender: (error) => {
                    throw error;
                },
                interpolate: (value, input, output) => {
                    const k = Math.min(1, Math.max(0, (value - input[0]) / (input[1] - input[0])));
                    return output[0] + (output[1] - output[0]) * k;
                },
                useCurrentFrame: () => globalThis.__frame,
                useVideoConfig: () => globalThis.__config,
            };
        }
        // The three.js landscape is data here: it is captured and serialised below, not drawn, so
        // the markup of a scene is exactly the SVG overlay the page also has to draw.
        if (name === "@remotion/three") {
            return {
                ThreeCanvas: ({children}) => {
                    globalThis.__landscape = children;
                    return null;
                },
            };
        }
        // `esModuleInterop` is off, so a default import compiles to `require("react").default`.
        if (name === "react") return {...React, default: React};
        if (name === "@react-three/fiber") {
            const camera = {position: {set() {}}, updateMatrixWorld() {}};
            return {useThree: () => camera};
        }
        return require(name);
    };
    new Function("require", "exports", "module", compiled)(mocked, exports, {exports});
    return exports;
};

const geometry = new Set([
    "coneGeometry", "boxGeometry", "planeGeometry", "cylinderGeometry", "dodecahedronGeometry",
    "sphereGeometry", "circleGeometry", "torusGeometry",
]);

// The three elements of a r3f tree, as names and props: enough to rebuild the same picture.
const serialize = (node) => {
    if (node === null || node === undefined || node === false || node === true) return null;
    if (typeof node === "string" || typeof node === "number") return node;
    if (Array.isArray(node)) return node.map(serialize).filter((child) => child !== null);
    const {type, props} = node;
    // The camera is a hook component (r3f's `useThree` + a layout effect, which a static render
    // never runs); its rule is checked against the formula in the test instead.
    if (typeof type === "function" && type.name === "TrackingCamera") return null;
    if (typeof type === "function") return serialize(type(props));
    // A fragment is a list, not an element: its children take its place.
    if (type === React.Fragment) return serialize(props.children);
    const name = String(type);
    if (name === "div") return null; // the ThreeCanvas mock itself
    const keep = {};
    for (const [key, value] of Object.entries(props)) {
        if (key === "children" || typeof value === "function") continue;
        keep[key] = Array.isArray(value) ? value.map((v) => (typeof v === "number" ? Number(v.toFixed(9)) : v)) : value;
    }
    const children = serialize(props.children);
    const out = {element: name, props: keep};
    if (geometry.has(name)) out.args = props.args ?? [];
    if (children !== null) out.children = children;
    return out;
};

// A static render executes the components, so the mock has the landscape by the time it returns.
const landscapeOf = (props) => {
    globalThis.__landscape = null;
    renderToStaticMarkup(chase.Chase(props));
    return serialize(globalThis.__landscape);
};

const chase = load("../../../local/remotion/src/prototype/ChaseScene.tsx");
const toba = load("../../../local/remotion/src/prototype/Toba.tsx");

const frames = [0, 30, 90, 150, 210, 300];
const record = [];
for (const frame of frames) {
    globalThis.__frame = frame;
    globalThis.__config = {durationInFrames: 300, fps: 30, width: 360, height: 640};
    // The prototype call `ChaseBundle` makes for a story-run@1 scene: time runs 0..10 over the scene.
    const time = (frame * 10) / 300;
    const plan = {environment: "forest", actors: {"timun-mas": ["walk", "look-back", "reach", "carry", "walk"]}};
    const cues = [
        {start: 0, frames: 60}, {start: 60, frames: 60}, {start: 120, frames: 60},
        {start: 180, frames: 60}, {start: 240, frames: 60},
    ];
    const render = (props) => renderToStaticMarkup(chase.Chase(props));
    const plain = {time, pixelRatio: 1};
    const played = {time, pixelRatio: 1, playback: {plan, cues}};
    const fields = {time, pixelRatio: 1, playback: {plan: {...plan, environment: "rice-fields"}, cues}};
    record.push({
        frame,
        time,
        markup: render(plain),
        played: render(played),
        landscape: landscapeOf(plain),
        fields: landscapeOf(fields),
    });
}

const tobaPlans = [
    {toba: true, environment: "lake", actors: {"toba": ["fish", "transform", "shout", "speak", "speak"], "samosir": ["fish", "startle", "run", "smile", "speak"]}},
    {toba: true, environment: "hill", actors: {"putri": ["walk", "speak", "walk", "speak", "walk"], "samosir": ["walk", "run", "startle", "walk", "run"], "toba": ["walk", "shout", "climb", "walk", "climb"]}},
    {toba: true, environment: "village", actors: {"toba": ["eat", "give", "speak", "point", "speak"], "putri": ["eat", "receive", "smile", "nod", "speak"]}},
];
const stories = [];
for (const frame of frames) {
    globalThis.__frame = frame;
    const cues = [
        {start: 0, frames: 60}, {start: 60, frames: 60}, {start: 120, frames: 60},
        {start: 180, frames: 60}, {start: 240, frames: 60},
    ];
    stories.push({
        frame,
        markup: tobaPlans.map((plan) => renderToStaticMarkup(React.createElement(toba.Toba, {plan, cues, frames: 300}))),
    });
}

process.stdout.write(JSON.stringify({frames, chase: record, toba: stories}, null, 1));
