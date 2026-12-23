// A compose `figure` drawn with a registered rigged model instead of the built-in primitives.
//
// Both renderers import this file, like `scene-3d.js`. A pose is a pure function of the scene and
// the clock: every frame sets the clips, their times and their weights from scratch, so seeking to
// a frame gives the same picture as playing up to it.
import {
    AnimationMixer, Box3, BoxGeometry, CylinderGeometry, Group, Mesh, MeshStandardMaterial,
    TorusGeometry, Vector3,
} from "three";
import { clone as cloneSkinned } from "three/addons/utils/SkeletonUtils.js";

/** The clips that end in a pose the person keeps; every other clip repeats. */
const HELD = new Set(["sit", "point", "fall"]);
/** How long one action takes to become the next, in ms. */
const FADE = 250;
/** The built-in figure fills this share of its height, so a rig in its place keeps the framing. */
const FILL = 0.95;
/** Degrees a person turns from the camera towards the side they face. */
const TURN = 30;
const STRIDE_TURN = 52;
const SLOTS = ["skin", "hair", "top", "bottom"];

/** `Armature|Walk` and `walk` are the same clip (`ve_contracts/humanoid.py: clip_name`). */
export const clipName = (raw) => raw.split("|").pop().trim().toLowerCase();

const windowOf = (motion, cues, duration) => (motion.sentences
    ? [cues[motion.sentences[0]]?.start, cues[motion.sentences[1] - 1]?.end]
    : (motion.t ?? [0, 1]).map((t) => duration * t));

/**
 * What a rigged person does at `ms`: one or two clips with their time and weight, and the turn.
 * `lengths` maps the clips the model has to their seconds.
 */
export function rigStateAt(scene, target, ms, cues, duration, lengths) {
    const spans = scene.motions
        .filter((m) => m.type === "action" && m.target === target)
        .map((m) => {
            const [start, end] = windowOf(m, cues, duration);
            return { name: lengths[m.action] ? m.action : "idle", start, end, speed: m.speed };
        })
        .filter(({ start, end }) => start !== undefined && end !== undefined && end > start)
        .sort((a, b) => a.start - b.start);
    // The person stands idle before, between and after the actions, except in a pose that is kept.
    const timeline = [{ name: "idle", start: -Infinity }];
    spans.forEach((span, i) => {
        timeline.push(span);
        if (HELD.has(span.name)) return;
        let end = span.end;
        if (span.name === "jump") {
            // A jump lands before the person stands still.
            const cycle = 1000 * lengths.jump / span.speed;
            end = span.start + Math.max(1, Math.ceil((end - span.start) / cycle - 1e-6)) * cycle;
        }
        if (!spans[i + 1] || spans[i + 1].start > end) timeline.push({ name: "idle", start: end });
    });
    let index = 0;
    while (index + 1 < timeline.length && timeline[index + 1].start <= ms) index++;

    const secondsOf = ({ name, start, speed = 1 }) => {
        const seconds = name === "idle" ? ms / 1000 : (ms - start) / 1000 * speed;
        return HELD.has(name) ? Math.min(seconds, lengths[name]) : seconds % lengths[name];
    };
    const now = timeline[index], before = timeline[index - 1];
    // A shot that opens with an action opens inside it; only a change on screen is blended.
    const k = before && now.start > 0 ? Math.min(1, (ms - now.start) / FADE) : 1;
    const weight = k * k * (3 - 2 * k);
    const plays = [{ name: now.name, seconds: secondsOf(now), weight }];
    if (weight < 1) plays.push({ name: before.name, seconds: secondsOf(before), weight: 1 - weight });
    const turnOf = ({ name }) => (name === "walk" || name === "run" ? STRIDE_TURN : TURN);
    const turn = turnOf(now) * weight + (weight < 1 ? turnOf(before) * (1 - weight) : 0);
    return { plays, turn };
}

/** A parsed GLB measured once: its clips by name, and the box it fills standing idle. */
export function prepareRig({ scene, animations }) {
    const clips = new Map();
    for (const clip of animations) {
        const name = clipName(clip.name);
        if (!clips.has(name)) clips.set(name, clip);
    }
    const idle = clips.get("idle");
    if (!idle) throw new Error("humanoid.no_idle: register a model with an idle clip");
    const mixer = new AnimationMixer(scene);
    mixer.clipAction(idle).play();
    mixer.setTime(0);
    scene.updateMatrixWorld(true);
    const box = new Box3().setFromObject(scene, true);
    mixer.stopAllAction();
    const height = box.max.y - box.min.y;
    if (!Number.isFinite(height) || height <= 0) throw new Error("humanoid.empty: select a visible mesh");
    const lengths = Object.fromEntries([...clips].map(([name, clip]) => [name, clip.duration]));
    return { scene, clips, lengths, box, height };
}

/** Another colour for a named material, keeping how much of its own colour it emits. */
const recolour = (material, colour) => {
    const share = Math.max(material.emissive.r, material.emissive.g, material.emissive.b)
        / Math.max(1e-6, material.color.r, material.color.g, material.color.b);
    material.color.set(colour);
    material.emissive.copy(material.color).multiplyScalar(share);
};

const boneNamed = (root, names) => {
    let found;
    root.traverse((node) => {
        const name = node.name.toLowerCase().replace(/^.*[:_]/, "");
        if (node.isBone && !found && names.includes(name)) found = node;
    });
    return found;
};

/** The accessories of the built-in figure, carried by the bones of the model. */
const dress = (root, rig, kind, colour) => {
    const bone = boneNamed(root, kind === "hat" || kind === "glasses"
        ? ["head"] : ["chest", "upperchest", "spine2", "spine"]);
    if (!bone) return;
    root.updateMatrixWorld(true);
    const at = bone.getWorldPosition(new Vector3());
    const top = rig.box.max.y, head = top - at.y;
    const part = (geometry, x, y, z, turn = 0) => {
        const mesh = new Mesh(geometry, new MeshStandardMaterial({ color: colour, roughness: 0.8 }));
        mesh.position.set(x, y, z);
        mesh.rotation.x = turn;
        mesh.updateMatrixWorld();
        bone.attach(mesh);
    };
    const h = rig.height;
    if (kind === "hat") {
        part(new CylinderGeometry(head * 0.62, head * 0.62, head * 0.05, 14), at.x, top - head * 0.24, at.z);
        part(new CylinderGeometry(head * 0.36, head * 0.44, head * 0.36, 14), at.x, top - head * 0.04, at.z);
    } else if (kind === "glasses") {
        for (const side of [-1, 1])
            part(new TorusGeometry(head * 0.1, head * 0.016, 6, 14), at.x + side * head * 0.135,
                at.y + head * 0.4, at.z + head * 0.36);
        part(new BoxGeometry(head * 0.08, head * 0.02, head * 0.02), at.x, at.y + head * 0.41, at.z + head * 0.36);
    } else if (kind === "backpack") {
        part(new BoxGeometry(h * 0.17, h * 0.21, h * 0.09), at.x, at.y + h * 0.05, at.z - h * 0.12);
    } else if (kind === "cape") {
        part(new BoxGeometry(h * 0.23, h * 0.42, h * 0.012), at.x, at.y - h * 0.08, at.z - h * 0.095, 0.1);
    }
};

/**
 * One person on stage. `group` stands with its feet on the origin at the figure's height;
 * `pose(state, opacity)` puts it in one state, whatever it showed before.
 */
export function rigInstance(rig, obj) {
    const root = cloneSkinned(rig.scene);
    const materials = [];
    root.traverse((node) => {
        if (!node.isMesh) return;
        // The box of the rest pose does not hold a jump or a stride.
        node.frustumCulled = false;
        const own = (material) => {
            const copy = material.clone();
            const slot = copy.name.trim().toLowerCase();
            if (SLOTS.includes(slot) && obj.appearance?.[slot]) recolour(copy, obj.appearance[slot]);
            materials.push(copy);
            return copy;
        };
        node.material = Array.isArray(node.material) ? node.material.map(own) : own(node.material);
    });
    const mixer = new AnimationMixer(root);
    const centre = rig.box.getCenter(new Vector3());
    if (obj.accessory && obj.accessory !== "none") {
        mixer.clipAction(rig.clips.get("idle")).play();
        mixer.setTime(0);
        dress(root, rig, obj.accessory, obj.palette.secondary);
        mixer.stopAllAction();
    }
    root.position.set(-centre.x, -rig.box.min.y, -centre.z);
    const turned = new Group();
    turned.add(root);
    const group = new Group();
    group.add(turned);
    group.scale.setScalar(FILL * obj.height / rig.height);
    const side = obj.facing === "left" ? -1 : 1;

    const pose = ({ plays, turn }, opacity = 1) => {
        mixer.stopAllAction();
        let mirrored = false;
        for (const { name, seconds, weight } of plays) {
            let clip = rig.clips.get(name);
            if (name === "point" && side < 0) {
                clip = rig.clips.get("point-right") ?? clip;
                mirrored = !rig.clips.has("point-right");
            }
            const action = mixer.clipAction(clip);
            action.reset().play();
            action.time = Math.min(seconds, clip.duration);
            action.setEffectiveWeight(weight);
        }
        mixer.update(0);
        // Without a clip for the other arm the whole person is mirrored, so the arm points the
        // way the figure faces.
        turned.scale.x = mirrored ? -1 : 1;
        turned.rotation.y = side * turn * Math.PI / 180;
        for (const material of materials) {
            material.transparent = opacity < 1;
            material.opacity = opacity;
        }
        group.updateMatrixWorld(true);
    };
    return { group, pose, lengths: rig.lengths };
}
