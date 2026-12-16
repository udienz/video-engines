import { Color, Euler, Matrix4, Quaternion, Vector3 } from "three";

export type Point = [number, number, number];
export type Cue = { start: number; end: number };
export type Scene = {
    projection: "flat" | "layered" | "perspective";
    background: string;
    ground?: { color: string };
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
    matrix: Matrix4;
    opacity: number;
    color: string;
    bend: { axis: "x" | "z"; offset: number; power: number }[];
    action?: { name: string; seconds: number };
};

const rad = Math.PI / 180;
const clamp = (t: number) => Math.max(0, Math.min(1, t));
const axisIndex = { x: 0, y: 1, z: 2 } as const;
const axis = (name: keyof typeof axisIndex) => axisIndex[name];

export const eased = (t: number, ease: string) => {
    if (ease === "smooth") return t * t * (3 - 2 * t);
    if (ease === "in") return t * t;
    if (ease === "out") return 1 - (1 - t) ** 2;
    return t;
};

const blend = (left: any, right: any, t: number): any => {
    if (typeof left === "string") return "#" + new Color(left).lerp(new Color(right), t).getHexString();
    if (Array.isArray(left)) return left.map((v, i) => v + (right[i] - v) * t);
    return left + (right - left) * t;
};

const height = (o: SceneObject): number => {
    if (o.kind === "sphere" || o.kind === "circle") return 2 * o.radius;
    if (o.kind === "ellipse") return 2 * o.radius[1];
    if (Array.isArray(o.size)) return o.size[1];
    return o.height ?? 0;
};

export const bendAt = (bend: ObjectState["bend"], fraction: number): Point => {
    const delta: Point = [0, 0, 0];
    for (const b of bend) delta[axis(b.axis)] += b.offset * clamp(fraction) ** b.power;
    return delta;
};

export function sceneStateAt(
    scene: Scene, ms: number, cues: Cue[], duration: number
): Map<string, ObjectState> {
    const objects = new Map(scene.objects.map((obj) => [obj.id, obj]));
    const motions = new Map<string, Motion[]>();
    for (const m of scene.motions) {
        const queue = motions.get(m.target) ?? [];
        queue.push(m);
        motions.set(m.target, queue);
    }
    const states = new Map<string, ObjectState>();

    const evaluate = (obj: SceneObject): ObjectState => {
        const cached = states.get(obj.id);
        if (cached) return cached;
        const parent = obj.parent ? evaluate(objects.get(obj.parent)!).matrix : new Matrix4();
        let position = [...obj.position] as Point;
        let rotation = [...obj.rotation] as Point;
        let { scale, opacity } = obj;
        let color = obj.color ?? "#ffffff";
        const bend: ObjectState["bend"] = [];
        let action: ObjectState["action"];
        const positionOffset: Point = [0, 0, 0];
        const rotationOffset: Point = [0, 0, 0];
        let constraint: Point | undefined;

        for (const m of motions.get(obj.id) ?? []) {
            const [start, end] = m.sentences
                ? [cues[m.sentences[0]]?.start, cues[m.sentences[1] - 1]?.end]
                : (m.t ?? [0, 1]).map((t) => duration * t);
            if (start === undefined || end === undefined || ms < start || end <= start) continue;
            const t = clamp((ms - start) / (end - start));
            const seconds = (Math.min(ms, end) - start) / 1000;
            const oscillation = () => m.amplitude * Math.sin(2 * Math.PI * seconds / m.period_s
                + m.phase_deg * rad) * Math.exp(-m.damping * seconds);
            if (m.type === "keyframes") {
                const keys = m.keys;
                const i = keys.findIndex((key: { t: number }) => key.t > t);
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
                    const [x, y, z] = new Vector3(...m.points[i + 1] as Point)
                        .sub(new Vector3(...m.points[i] as Point)).toArray();
                    if (scene.projection === "flat") rotation = [0, 0, Math.atan2(y, x) / rad];
                    else rotation = [0, Math.atan2(-z, x) / rad, 0];
                }
            } else if (m.type === "follow" || m.type === "orbit") {
                const leader = m.leader ?? m.around;
                let anchor: Vector3;
                if (leader) {
                    const leaderObject = objects.get(leader)!;
                    const found = evaluate(leaderObject);
                    const top = m.point === "top";
                    const [x, , z] = top ? bendAt(found.bend, 1) : [0, 0, 0];
                    anchor = new Vector3(x, top ? height(leaderObject) / 2 : 0, z).applyMatrix4(found.matrix);
                } else {
                    anchor = new Vector3(...m.center as Point);
                }
                if (m.type === "follow") {
                    anchor.add(new Vector3(...m.offset as Point));
                } else {
                    const angle = 2 * Math.PI * seconds / m.period_s;
                    const i = axis(m.axis);
                    const offset: Point = [0, 0, 0];
                    offset[(i + 1) % 3] = Math.cos(angle) * m.radius;
                    offset[(i + 2) % 3] = Math.sin(angle) * m.radius;
                    anchor.add(new Vector3(...offset));
                }
                constraint = anchor.applyMatrix4(parent.clone().invert()).toArray();
            } else if (m.type === "action") {
                action = { name: m.action, seconds: seconds * m.speed };
            }
        }
        const local = (constraint ?? position).map((v, i) => v + positionOffset[i]) as Point;
        const angles = rotation.map((v, i) => (v + rotationOffset[i]) * rad) as Point;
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
