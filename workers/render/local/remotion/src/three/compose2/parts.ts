// Named motion tracks for compose@2 characters, evaluated on the frame clock.
// A character is a tree of verified image parts; an action is one track per moving part.
// Pure functions only: the component and the node test import this file.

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

const clamp = (t: number) => Math.max(0, Math.min(1, t));

/** The same four easings compose@1 uses, kept here so the track evaluator stands alone. */
const eased = (t: number, ease: string) => {
    if (ease === "smooth") return t * t * (3 - 2 * t);
    if (ease === "in") return t * t;
    if (ease === "out") return 1 - (1 - t) ** 2;
    return t;
};

/** The value of one track at a normalized progress, eased between its keys. */
export function trackValue(track: Track, progress: number) {
    const keys = track.keys;
    const t = clamp(progress);
    if (t <= keys[0].t) return keys[0].value;
    if (t >= keys[keys.length - 1].t) return keys[keys.length - 1].value;
    const index = keys.findIndex((key) => key.t > t);
    const left = keys[index - 1], right = keys[index];
    const k = eased((t - left.t) / (right.t - left.t), track.ease ?? "linear");
    if (Array.isArray(left.value) && Array.isArray(right.value)) {
        return [
            left.value[0] + (right.value[0] - left.value[0]) * k,
            left.value[1] + (right.value[1] - left.value[1]) * k,
        ] as [number, number];
    }
    return (left.value as number) + ((right.value as number) - (left.value as number)) * k;
}

/** The action a character is playing at `ms`, from its own motion window, or undefined. */
export function actionAt(
    motions: Record<string, any>[],
    target: string,
    ms: number,
    cues: { start: number; end: number }[],
    duration: number,
): { name: string; progress: number } | undefined {
    let playing: { name: string; start: number; end: number } | undefined;
    for (const motion of motions) {
        if (motion.target !== target || motion.type !== "action") continue;
        const [start, end] = motion.sentences
            ? [cues[motion.sentences[0]]?.start, cues[motion.sentences[1] - 1]?.end]
            : (motion.t ?? [0, 1]).map((t: number) => duration * t);
        if (start === undefined || end === undefined || end <= start) continue;
        if (ms < start || ms >= end) continue;
        playing = { name: motion.action, start, end };
    }
    if (!playing) return undefined;
    return { name: playing.name, progress: (ms - playing.start) / (playing.end - playing.start) };
}

/** Every part's local transform at one progress of one action. */
export function partTransforms(
    character: Character,
    action: string | undefined,
    progress: number,
): Map<string, Transform> {
    const out = new Map<string, Transform>();
    const tracks = (action && character.actions[action]) || {};
    for (const part of character.parts) {
        const transform: Transform = {
            position: [...(part.position ?? [0, 0])] as [number, number],
            rotation: part.rotation ?? 0,
            scale: part.scale ?? 1,
        };
        const track = tracks[part.id];
        if (track) {
            const value = trackValue(track, progress);
            if (track.property === "position" && Array.isArray(value)) transform.position = value;
            if (track.property === "rotation" && !Array.isArray(value)) transform.rotation = value;
            if (track.property === "scale" && !Array.isArray(value)) transform.scale = value;
        }
        out.set(part.id, transform);
    }
    return out;
}
