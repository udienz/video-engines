// Freezes the scene semantics both renderers share: object/motion state, character tracks, figure
// poses and camera poses, taken from the golden compose fixtures
// (workers/render/local/fixtures/compose2) — the same scenes the parity test feeds the page.
//
//   python3 make_plan.py --out /tmp/e2plan
//   node --experimental-strip-types scene-3d-golden.mjs /tmp/e2plan/plan.json > scene-3d.golden.json
//
// Matrix elements are rounded to 12 decimals: the port and the arithmetic it replaced both use
// float64, so anything above that is noise from the write-out, not a picture difference.
import {readFileSync} from "node:fs";

// `--legacy` reads the four modules this file replaced, so the frozen golden below records what the
// Remotion renderer drew before the port, not what the port says about itself.
const legacy = process.argv.includes("--legacy");
const source = legacy
    ? {
          ...(await import("../three/compose/state.ts")),
          ...(await import("../three/compose2/parts.ts")),
          ...(await import("../three/compose/figure.ts")),
          ...(await import("../three/common/camera.ts")),
      }
    : await import("./scene-3d.js");
const {actionAt, figurePose, partTransforms, poseAt, sceneStateAt, trackValue} = source;

const round = (v) => (typeof v === "number" ? Number(v.toFixed(12)) : v);
const roundAll = (value) =>
    Array.isArray(value)
        ? value.map(roundAll)
        : value && typeof value === "object"
          ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, roundAll(v)]))
          : round(value);

const plan = JSON.parse(readFileSync(process.argv.find((arg) => arg.endsWith(".json")), "utf8"));
const FPS = plan.fps ?? 30;
// Every scene is evaluated at the same relative moments: the first frame, a quarter, the middle,
// three quarters (the last frame is one before the end).
const fractions = [0, 0.25, 0.5, 0.75, 1];

const scenes = plan.scenes.map((entry) => {
    const shot = entry.shots[0];
    const duration = (shot.frames ?? shot.duration ?? entry.frames) / FPS * 1000;
    const cues = [{start: 0, end: duration / 2}, {start: duration / 2, end: duration}];
    const frames = fractions.map((f) =>
        Math.max(0, Math.round((entry.frames - 1) * f)),
    );
    const states = frames.map((frame) => {
        const ms = (frame / FPS) * 1000;
        const map = sceneStateAt(shot.params, ms, cues, duration);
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
                        action: state.action ? {name: state.action.name, seconds: round(state.action.seconds)} : null,
                    },
                ]),
            ),
            actions: shot.params.objects.map((object) =>
                actionAt(shot.params.motions, object.id, ms, cues, duration) ?? null,
            ),
        };
    });
    const characters = shot.params.objects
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
    // The inputs travel with the expected output, so the test needs nothing but this file.
    return {
        id: entry.id,
        template: shot.template,
        fps: FPS,
        frames: entry.frames,
        shotFrames: shot.frames ?? shot.duration ?? entry.frames,
        cues: roundAll(cues),
        params: shot.params,
        states,
        characters,
    };
});

// A track on its own, so an easing change shows up even if no fixture action uses it.
const track = {property: "rotation", keys: [{t: 0, value: 0}, {t: 0.6, value: 40}, {t: 1, value: 0}]};
const tracks = {
    linear: [0, 0.3, 0.6, 0.8, 1].map((p) => round(trackValue(track, p))),
    smooth: [0, 0.3, 0.6, 0.8, 1].map((p) => round(trackValue({...track, ease: "smooth"}, p))),
    in: [0, 0.3, 0.6, 0.8, 1].map((p) => round(trackValue({...track, ease: "in"}, p))),
    out: [0, 0.3, 0.6, 0.8, 1].map((p) => round(trackValue({...track, ease: "out"}, p))),
};

const palette = {primary: "#356d8c", secondary: "#b8543f", skin: "#f0c9a4"};
const figures = [];
for (const body of ["biped", "quadruped", "bird"]) {
    for (const action of ["idle", "walk", "run", "jump", "sit", "wave", "point", "carry", "talk", "look", "fall"]) {
        for (const seconds of [0, 0.37]) {
            figures.push({
                body, action, seconds, face: action === "talk",
                accessory: action === "wave" ? "hat" : "none",
                parts: roundAll(figurePose(body, palette, action === "talk", action === "wave" ? "hat" : "none", action, seconds)),
            });
        }
    }
}

const cameras = [
    {move: "orbit", from: {angle: 0, dist: 8, height: 1, target: [0, 0, 0], fov: 32},
        to: {angle: 1.2, dist: 5, height: 2.4, target: [0, 0.5, 0], fov: 40}, ease: "smooth"},
    {move: "dolly", from: {pos: [0, 0, 12], target: [0, 0, 0]}, to: {pos: [0, 0, 4], target: [0, 0, 0]}},
    {move: "fly", from: {pos: [6, 3, 6], target: [0, 0, 0], fov: 45}, to: {pos: [-2, 1, 9], target: [0, 1, 0]}, ease: "linear"},
    {move: "static", from: {pos: [0, 0, 8], target: [0, 0, 0]}},
];
const fallback = {move: "static", from: {pos: [0, 0, 12], target: [0, 0, 0], fov: 45}};
const poses = cameras.map((camera) => ({
    move: camera.move,
    at: [0, 0.25, 0.5, 0.75, 1].map((t) => roundAll(poseAt(camera, fallback, t))),
}));

process.stdout.write(
    JSON.stringify({scenes, tracks, figures, poses}, null, 1) + "\n",
);
