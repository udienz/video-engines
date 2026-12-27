// The scene semantics live in `src/shared/scene-3d.js`, because the HyperFrames renderer draws the
// same scenes from the same rules (workers/render/hyperframes). This module keeps the types the
// Remotion compositions are written against and re-exports the evaluator, so a change to a motion,
// an easing or a parent transform changes both renderers at once — there is no second copy to drift.
export type Point = [number, number, number];
export type Cue = { start: number; end: number };
export type Scene = {
    projection: "flat" | "layered" | "perspective";
    background: string;
    ground?: { color: string };
    stage?: { picture?: string; floor?: number };
    camera?: Record<string, any>;
    objects: SceneObject[];
    motions: Motion[];
};
export type SceneObject = {
    id: string;
    kind: string;
    parent?: string;
    position: Point;
    rotation: Point;
    scale: number;
    opacity: number;
    color?: string;
    edges: boolean;
    [key: string]: any;
};
type Motion = {
    type: string;
    target: string;
    t?: [number, number];
    sentences?: [number, number];
    [key: string]: any;
};
export type ObjectState = {
    matrix: import("three").Matrix4;
    opacity: number;
    color: string;
    bend: { axis: "x" | "z"; offset: number; power: number }[];
    action?: { name: string; seconds: number };
};

export { bendAt, clipSecondsAt, eased, sceneStateAt } from "../../shared/scene-3d.js";
