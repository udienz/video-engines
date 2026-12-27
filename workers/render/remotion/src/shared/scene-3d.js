// The scene semantics of the declarative 3D shots, once: the object/motion evaluator of compose@1,
// the character tracks of compose@2, the figure vocabulary, and the camera pose.
//
// Both renderers import this file. The Remotion compositions import it through their own TS
// modules (`three/compose/state.ts`, `three/compose2/parts.ts`, `three/compose/figure.ts`,
// `three/common/camera.ts`), and the HyperFrames page gets a copy of it in its project directory
// (`ve_worker_render/hyperframes.py: project`), with `three` mapped to the same pinned build.
// One rule, two pictures: a motion that moves an object here moves it in both renderers, because
// there is only one implementation to diverge from.
import { Color, Euler, Matrix4, Quaternion, Vector3 } from "three";

export const clamp01 = (v) => Math.min(1, Math.max(0, v));
export const mix = (a, b, t) => a + (b - a) * t;
export const smooth = (a, b, v) => {
    const t = clamp01((v - a) / (b - a));
    return t * t * (3 - 2 * t);
};
export const ease = (t) => smooth(0, 1, t);

/** Deterministic pseudo random number in 0..1 for an integer pair and a seed. */
export const hash = (i, j = 0, seed = 0) => {
    const s = Math.sin(i * 127.1 + j * 311.7 + seed * 74.7) * 43758.5453;
    return s - Math.floor(s);
};

const rad = Math.PI / 180;
const axisIndex = { x: 0, y: 1, z: 2 };
const axis = (name) => axisIndex[name];

/** The four easings a motion or a keyframe names. */
export const eased = (t, easing) => {
    if (easing === "smooth") return t * t * (3 - 2 * t);
    if (easing === "in") return t * t;
    if (easing === "out") return 1 - (1 - t) ** 2;
    return t;
};

const blend = (left, right, t) => {
    if (typeof left === "string") return "#" + new Color(left).lerp(new Color(right), t).getHexString();
    if (Array.isArray(left)) return left.map((v, i) => v + (right[i] - v) * t);
    return left + (right - left) * t;
};

/** The outline colour that keeps a label readable on any background: dark around light text. */
export const labelHalo = (color) => {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
    return 0.299 * r + 0.587 * g + 0.114 * b > 128 ? "#0b1220" : "#f8fafc";
};

/** The height an object occupies, used when something follows it at its top. */
export const height = (o) => {
    if (o.kind === "sphere" || o.kind === "circle") return 2 * o.radius;
    if (o.kind === "ellipse") return 2 * o.radius[1];
    if (Array.isArray(o.size)) return o.size[1];
    return o.height ?? 0;
};

export const bendAt = (bend, fraction) => {
    const delta = [0, 0, 0];
    for (const b of bend) delta[axis(b.axis)] += b.offset * clamp01(fraction) ** b.power;
    return delta;
};

/**
 * Every object's world matrix and look at `ms` of a scene lasting `duration`, with motions bounded
 * either by `t` fractions of the scene or by the sentence cues (`sentences`).
 */
export function sceneStateAt(scene, ms, cues, duration) {
    const objects = new Map(scene.objects.map((obj) => [obj.id, obj]));
    const motions = new Map();
    for (const m of scene.motions) {
        const queue = motions.get(m.target) ?? [];
        queue.push(m);
        motions.set(m.target, queue);
    }
    const states = new Map();

    const evaluate = (obj) => {
        const cached = states.get(obj.id);
        if (cached) return cached;
        const parent = obj.parent ? evaluate(objects.get(obj.parent)).matrix : new Matrix4();
        let position = [...obj.position];
        let rotation = [...obj.rotation];
        let { scale, opacity } = obj;
        let color = obj.color ?? "#ffffff";
        const bend = [];
        let action;
        const positionOffset = [0, 0, 0];
        const rotationOffset = [0, 0, 0];
        let constraint;

        for (const m of motions.get(obj.id) ?? []) {
            const [start, end] = m.sentences
                ? [cues[m.sentences[0]]?.start, cues[m.sentences[1] - 1]?.end]
                : (m.t ?? [0, 1]).map((t) => duration * t);
            if (start === undefined || end === undefined || ms < start || end <= start) continue;
            const t = clamp01((ms - start) / (end - start));
            const seconds = (Math.min(ms, end) - start) / 1000;
            const oscillation = () => m.amplitude * Math.sin(2 * Math.PI * seconds / m.period_s
                + m.phase_deg * rad) * Math.exp(-m.damping * seconds);
            if (m.type === "keyframes") {
                const keys = m.keys;
                const i = keys.findIndex((key) => key.t > t);
                const value = i === 0 ? keys[0].value : i === -1 ? keys.at(-1).value
                    : blend(keys[i - 1].value, keys[i].value, eased(
                        (t - keys[i - 1].t) / (keys[i].t - keys[i - 1].t), m.ease
                    ));
                if (m.property === "position") position = value;
                if (m.property === "rotation") rotation = value;
                if (m.property === "scale") scale = value;
                if (m.property === "opacity") opacity = value;
                if (m.property === "color") color = value;
            } else if (m.type === "oscillate") {
                const offset = m.property === "position" ? positionOffset : rotationOffset;
                offset[axis(m.axis)] += oscillation();
            } else if (m.type === "spin") {
                rotationOffset[axis(m.axis)] += 360 * m.turns_per_s * seconds;
            } else if (m.type === "bend") {
                bend.push({ axis: m.axis, offset: oscillation(), power: m.profile === "quadratic" ? 2 : 1 });
            } else if (m.type === "path") {
                const progress = eased(t, m.ease) * (m.points.length - 1);
                const i = Math.min(Math.floor(progress), m.points.length - 2);
                constraint = blend(m.points[i], m.points[i + 1], progress - i);
                if (m.orient) {
                    const [x, y, z] = new Vector3(...m.points[i + 1])
                        .sub(new Vector3(...m.points[i])).toArray();
                    if (scene.projection === "flat") rotation = [0, 0, Math.atan2(y, x) / rad];
                    else rotation = [0, Math.atan2(-z, x) / rad, 0];
                }
            } else if (m.type === "follow" || m.type === "orbit") {
                const leader = m.leader ?? m.around;
                let anchor;
                if (leader) {
                    const leaderObject = objects.get(leader);
                    const found = evaluate(leaderObject);
                    const top = m.point === "top";
                    const [x, , z] = top ? bendAt(found.bend, 1) : [0, 0, 0];
                    anchor = new Vector3(x, top ? height(leaderObject) / 2 : 0, z).applyMatrix4(found.matrix);
                } else {
                    anchor = new Vector3(...m.center);
                }
                if (m.type === "follow") {
                    anchor.add(new Vector3(...m.offset));
                } else {
                    const angle = 2 * Math.PI * seconds / m.period_s;
                    const i = axis(m.axis);
                    const offset = [0, 0, 0];
                    offset[(i + 1) % 3] = Math.cos(angle) * m.radius;
                    offset[(i + 2) % 3] = Math.sin(angle) * m.radius;
                    anchor.add(new Vector3(...offset));
                }
                constraint = anchor.applyMatrix4(parent.clone().invert()).toArray();
            } else if (m.type === "action") {
                action = { name: m.action, seconds: seconds * m.speed };
            }
        }
        const local = (constraint ?? position).map((v, i) => v + positionOffset[i]);
        const angles = rotation.map((v, i) => (v + rotationOffset[i]) * rad);
        const matrix = parent.clone().multiply(new Matrix4().compose(
            new Vector3(...local), new Quaternion().setFromEuler(new Euler(...angles)),
            new Vector3(scale, scale, scale),
        ));
        const value = { matrix, color, opacity, bend, action };
        states.set(obj.id, value);
        return value;
    };

    for (const obj of scene.objects) evaluate(obj);
    return states;
}

/** The value of one character track at a normalized progress, eased between its keys. */
export function trackValue(track, progress) {
    const keys = track.keys;
    const t = clamp01(progress);
    if (t <= keys[0].t) return keys[0].value;
    if (t >= keys[keys.length - 1].t) return keys[keys.length - 1].value;
    const index = keys.findIndex((key) => key.t > t);
    const left = keys[index - 1], right = keys[index];
    const k = eased((t - left.t) / (right.t - left.t), track.ease ?? "linear");
    if (Array.isArray(left.value) && Array.isArray(right.value)) {
        return [
            left.value[0] + (right.value[0] - left.value[0]) * k,
            left.value[1] + (right.value[1] - left.value[1]) * k,
        ];
    }
    return left.value + (right.value - left.value) * k;
}

/** The action a character is playing at `ms`, from its own motion window, or undefined. */
export function actionAt(motions, target, ms, cues, duration) {
    let playing;
    for (const motion of motions) {
        if (motion.target !== target || motion.type !== "action") continue;
        const [start, end] = motion.sentences
            ? [cues[motion.sentences[0]]?.start, cues[motion.sentences[1] - 1]?.end]
            : (motion.t ?? [0, 1]).map((t) => duration * t);
        if (start === undefined || end === undefined || end <= start) continue;
        if (ms < start || ms >= end) continue;
        playing = { name: motion.action, start, end };
    }
    if (!playing) return undefined;
    return { name: playing.name, progress: (ms - playing.start) / (playing.end - playing.start) };
}

/**
 * Seconds into the clip a model carries, at `ms`. Without a `clip` motion the clip loops for as
 * long as the shot lasts. With one the model holds its pose until the narration reaches the
 * movement, plays the named stretch (or its natural pace), and holds the pose it ends in.
 */
export function clipSecondsAt(motions, target, ms, cues, duration, length) {
    const clips = motions.filter((motion) => motion.type === "clip" && motion.target === target);
    if (!clips.length) return ms / 1000;
    const timed = clips.map((motion) => {
        const [start, end] = motion.sentences
            ? [cues[motion.sentences[0]]?.start, cues[motion.sentences[1] - 1]?.end]
            : (motion.t ?? [0, 1]).map((t) => duration * t);
        return { motion, start, end };
    }).filter(({ start, end }) => start !== undefined && end > start)
        .sort((a, b) => a.start - b.start);
    let at = (timed[0]?.motion.from ?? 0) * length;
    for (const { motion, start, end } of timed) {
        if (ms < start) break;
        const t = clamp01((ms - start) / (end - start));
        if (motion.from === undefined) at += (Math.min(ms, end) - start) / 1000;
        else at = mix(motion.from, motion.to, eased(t, motion.ease)) * length;
    }
    return at;
}

/** Every part's local transform at one progress of one action. */
export function partTransforms(character, action, progress) {
    const out = new Map();
    const tracks = (action && character.actions[action]) || {};
    for (const part of character.parts) {
        const transform = {
            position: [...(part.position ?? [0, 0])],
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

/** The primitive parts of a figure at one action and clock reading (`seconds`). */
export function figurePose(
    body, palette, face, accessory, action = "idle", seconds = 0
) {
    const parts = [];
    const sphere = (from, size, color) => parts.push({ kind: "sphere", from, size, color });
    const box = (from, size, color) => parts.push({ kind: "box", from, size, color });
    const rod = (from, to, radius, color) =>
        parts.push({ kind: "rod", from, to, size: [radius, 1, radius], color });

    const gait = action === "walk" ? 0.13 : action === "run" ? 0.24 : 0;
    const step = gait * Math.sin(seconds * (action === "run" ? 15 : 9));
    const lift = action === "jump" ? 0.25 * Math.abs(Math.sin(seconds * 5)) : 0;
    const sit = action === "sit" ? -0.16 : 0;
    const torsoY = (body === "biped" ? 0.55 : 0.39) + lift + sit;
    sphere([0, torsoY, 0], body === "biped" ? [0.17, 0.24, 0.12] : [0.29, 0.16, 0.15], palette.primary);
    const head = body === "biped" ? [0.02, torsoY + 0.25, 0] : [0.28, torsoY + 0.13, 0];
    if (action === "look") head[0] += 0.05 * Math.sin(seconds * 3);
    sphere(head, [0.12, 0.13, 0.12], palette.skin);
    if (face) {
        sphere([head[0] + 0.06, head[1] + 0.035, 0.105], [0.027, 0.028, 0.017], "#151823");
        if (action === "talk") sphere(
            [head[0] + 0.095, head[1] - 0.05, 0.067],
            [0.023, 0.01 + 0.02 * Math.abs(Math.sin(seconds * 18)), 0.024],
            palette.secondary,
        );
    }
    if (accessory === "hat") box([head[0], head[1] + 0.13, 0], [0.29, 0.07, 0.29], palette.secondary);
    if (accessory === "backpack" || accessory === "cape")
        box([-0.13, torsoY - (accessory === "cape" ? 0.11 : 0), -0.11],
            [0.17, accessory === "cape" ? 0.37 : 0.2, 0.08], palette.secondary);
    if (accessory === "glasses")
        box([head[0] + 0.055, head[1] + 0.035, 0.119], [0.14, 0.036, 0.024], palette.secondary);

    if (body === "biped" || body === "quadruped") {
        const hips = body === "biped" ? [0] : [-0.17, 0.17];
        hips.forEach((x, index) => {
            for (const side of [-1, 1]) {
                const swing = step * side * (-1) ** index;
                rod([x, torsoY - 0.09, side * 0.08],
                    [x + swing + (action === "sit" ? 0.18 : 0), 0.05 + lift + Math.max(0, swing / 2), side * 0.11],
                    0.035, palette.secondary);
            }
        });
    }
    if (body === "biped") {
        for (const side of [-1, 1]) {
            const arm = [step * -side, torsoY - 0.18, side * 0.18];
            if (side === 1 && action === "wave")
                arm.splice(0, 3, 0.06 + 0.1 * Math.sin(seconds * 10), torsoY + 0.29, 0.16);
            if (action === "point" || action === "carry")
                arm.splice(0, 3, 0.29, torsoY + (action === "point" ? 0.11 : -0.05), side * 0.18);
            rod([0, torsoY + 0.1, side * 0.11], arm, 0.032, palette.skin);
        }
    }
    if (body === "bird") {
        for (const side of [-1, 1]) {
            const flap = 0.18 * Math.sin(seconds * 9);
            rod([0, torsoY, side * 0.1], [-0.1, torsoY + flap, side * 0.41],
                0.063, palette.secondary);
        }
    }
    if (action === "fall") {
        const angle = Math.min(seconds * 2, Math.PI / 2);
        const turn = ([x, y, z]) => [
            x * Math.cos(angle) + y * Math.sin(angle),
            y * Math.cos(angle) - x * Math.sin(angle), z,
        ];
        return parts.map((part) => ({ ...part, from: turn(part.from), to: part.to && turn(part.to) }));
    }
    return parts;
}

const lerp3 = (a, b, t) => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)];

/**
 * Camera pose at progress t (0..1) for a template camera. A camera without `from` falls back to
 * the template default, so a template always has a usable view. orbit: from/to
 * {angle, dist, height, target}; dolly and fly: from/to {pos, target}; static: from only.
 */
export const poseAt = (spec, fallback, t) => {
    const cam = spec && spec.from ? spec : fallback;
    const k = cam.ease === "linear" ? t : ease(t);
    const from = cam.from ?? {};
    const to = cam.to ?? from;
    if (cam.move === "orbit") {
        const target = lerp3(from.target ?? [0, 0, 0], to.target ?? from.target ?? [0, 0, 0], k);
        const angle = mix(from.angle ?? 0, to.angle ?? from.angle ?? 0, k);
        const dist = mix(from.dist ?? 8, to.dist ?? from.dist ?? 8, k);
        const height = mix(from.height ?? 1, to.height ?? from.height ?? 1, k);
        return {
            pos: [target[0] + Math.sin(angle) * dist, target[1] + height, target[2] + Math.cos(angle) * dist],
            target,
            fov: from.fov ?? 32,
        };
    }
    const pos = cam.move === "static" ? (from.pos ?? [0, 0, 8]) : lerp3(from.pos ?? [0, 0, 8], to.pos ?? from.pos ?? [0, 0, 8], k);
    const target = cam.move === "static" ? (from.target ?? [0, 0, 0]) : lerp3(from.target ?? [0, 0, 0], to.target ?? from.target ?? [0, 0, 0], k);
    return { pos, target, fov: from.fov ?? 32 };
};

/** Place a three camera at a pose; both renderers call this so a view is framed identically. */
export const applyPose = (camera, p) => {
    camera.position.set(...p.pos);
    camera.fov = p.fov;
    camera.near = 0.1;
    camera.far = 400;
    camera.up.set(0, 1, 0);
    camera.lookAt(new Vector3(...p.target));
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
};
