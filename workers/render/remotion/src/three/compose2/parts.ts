// Named motion tracks for compose@2 characters, evaluated on the frame clock.
// A character is a tree of verified image parts; an action is one track per moving part.
// The evaluator is `src/shared/scene-3d.js`, which the HyperFrames page imports too: one clock,
// one set of tracks, two renderers.
export type Part = {
    id: string;
    parent?: string;
    image: string;
    size: [number, number];
    anchor?: [number, number];
    position?: [number, number];
    rotation?: number;
    scale?: number;
};

export type Track = {
    property: "rotation" | "position" | "scale";
    keys: { t: number; value: number | [number, number] }[];
    ease?: string;
};

export type Character = {
    id: string;
    parts: Part[];
    actions: Record<string, Record<string, Track>>;
};

export type Transform = { position: [number, number]; rotation: number; scale: number };

export { actionAt, partTransforms, trackValue } from "../../shared/scene-3d.js";
