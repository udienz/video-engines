// The HyperFrames page's half of the 3D catalogue: it turns the tree `scene-3d-catalogue.js` builds
// into three objects and draws them on the page's canvas.
//
// It is an adapter and nothing else. What a template looks like at a moment of a shot is decided in
// `scene-3d-catalogue.js` (held against the React/r3f components by `scene-3d-catalogue.test.mjs`),
// and the framing is `poseAt` on the manifest's own camera. This file knows the three classes, how a
// caption becomes a sprite texture, and how a verified GLB is measured and scaled, which is what the
// composition's `Model` component does with the same bytes.
import {
    AnimationMixer,
    Box3, CanvasTexture, Color, ConeGeometry, CylinderGeometry, DirectionalLight, DoubleSide, Group,
    HemisphereLight, IcosahedronGeometry, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial,
    MeshStandardMaterial, PerspectiveCamera, PointLight, RingGeometry, SphereGeometry, Sprite,
    SpriteMaterial, TorusGeometry, TorusKnotGeometry, Vector3, BoxGeometry, CircleGeometry,
    DodecahedronGeometry, PlaneGeometry,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { applyPose } from "./scene-3d.js";
import { discard } from "./scene-3d-build.js";
import { catalogueFrame, catalogueManifest } from "./scene-3d-catalogue.js";
import { modelClips, modelsReady, verifiedModel } from "./scene-3d-page.js";

/** The geometries a catalogue tree can name, with the arguments the components pass. */
const GEOMETRIES = {
    boxGeometry: BoxGeometry,
    sphereGeometry: SphereGeometry,
    cylinderGeometry: CylinderGeometry,
    coneGeometry: ConeGeometry,
    torusGeometry: TorusGeometry,
    torusKnotGeometry: TorusKnotGeometry,
    planeGeometry: PlaneGeometry,
    ringGeometry: RingGeometry,
    circleGeometry: CircleGeometry,
    dodecahedronGeometry: DodecahedronGeometry,
    icosahedronGeometry: IcosahedronGeometry,
    roundedBoxGeometry: RoundedBoxGeometry,
};

const geometryOf = (node) => {
    const make = GEOMETRIES[node.geometry];
    if (!make) throw new Error(`template_missing: the page cannot draw ${node.geometry}`);
    return new make(...(node.args ?? []));
};

const materialOf = (material) => {
    const options = {};
    for (const [key, value] of Object.entries(material)) {
        if (key === "kind") continue;
        options[key] = value;
    }
    if (material.opacity !== undefined && material.transparent === undefined)
        options.transparent = material.opacity < 1;
    if (options.side === 2) options.side = DoubleSide;
    return material.kind === "basic"
        ? new MeshBasicMaterial(options)
        : new MeshStandardMaterial(options);
};

/** A caption sprite: the same 512x96 canvas `Domain.Compare` draws its label on. */
const labelTexture = (text) => {
    const canvas = document.createElement("canvas");
    canvas.width = 512;
    canvas.height = 96;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#11213a";
    ctx.fillRect(0, 0, 512, 96);
    ctx.fillStyle = "white";
    ctx.font = "bold 54px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(text, 256, 69);
    const texture = new CanvasTexture(canvas);
    texture.needsUpdate = true;
    return texture;
};

const place = (object, node) => {
    if (node.position) object.position.fromArray(node.position);
    if (node.rotation) object.rotation.set(...node.rotation);
    if (node.quaternion) object.quaternion.fromArray(node.quaternion);
    if (node.scale !== undefined) {
        if (Array.isArray(node.scale)) object.scale.fromArray(node.scale);
        else object.scale.setScalar(node.scale);
    }
    return object;
};

// A verified GLB, measured and centred once per model and highlight, exactly as
// `templates/model_showcase/index.tsx` loads it: the bundle's own bytes, nothing from the network.
const models = new Map();
export const modelFor = (hash, part) => {
    const key = `${hash}:${part}`;
    const known = models.get(key);
    if (known) return known;
    const entry = { group: null };
    models.set(key, entry);
    entry.ready = (async () => {
        verifiedModel(hash);
        await modelsReady();
        const raw = verifiedModel(hash);
        if (!raw) throw new Error("model.missing: select a verified asset");
        const scene = raw.clone(true);
        const box = new Box3().setFromObject(scene);
        const span = box.getSize(new Vector3()).length();
        if (!Number.isFinite(span) || !span) throw new Error("model.empty: select a visible mesh");
        scene.position.sub(box.getCenter(new Vector3()));
        let index = 0;
        scene.traverse((child) => {
            if (!(child instanceof Mesh)) return;
            if (!child.geometry.attributes.normal) child.geometry.computeVertexNormals();
            if (++index === part)
                child.material = new MeshStandardMaterial({ color: "#ffb627", roughness: 0.6 });
        });
        if (part > index)
            throw new Error("model.part: select an existing mesh or disable highlighting");
        const group = new Group();
        group.add(scene);
        group.scale.setScalar(4 / span);
        group.userData.kept = true;
        const clips = modelClips(hash);
        const mixer = clips.length ? new AnimationMixer(scene) : null;
        for (const clip of clips) mixer.clipAction(clip).play();
        const length = Math.max(0, ...clips.map((clip) => clip.duration)) || 1;
        entry.length = length;
        entry.pose = (seconds) => mixer?.setTime(seconds % length);
        entry.group = group;
        return group;
    })();
    return entry;
};

/** Every model the tree names, so a frame is never drawn with a hole where a model belongs. */
const modelHashesOf = (nodes) => {
    const found = [];
    const walk = (node) => {
        if (Array.isArray(node)) return node.forEach(walk);
        if (!node || typeof node !== "object") return;
        if (node.type === "model" && node.hash) found.push([node.hash, node.part ?? 0]);
        if (node.children) node.children.forEach(walk);
    };
    walk(nodes);
    return found;
};

const build = (node) => {
    if (node.type === "group") {
        const group = place(new Group(), node);
        for (const child of node.children ?? []) group.add(build(child));
        return group;
    }
    if (node.type === "mesh") {
        const mesh = place(new Mesh(geometryOf(node), materialOf(node.material ?? {})), node);
        for (const child of node.children ?? []) mesh.add(build(child));
        return mesh;
    }
    if (node.type === "instanced") {
        const mesh = new InstancedMesh(geometryOf(node), materialOf(node.material ?? {}), node.count);
        const matrix = new Matrix4();
        const color = new Color();
        (node.matrices ?? []).forEach((elements, i) => mesh.setMatrixAt(i, matrix.fromArray(elements)));
        (node.colors ?? []).forEach((rgb, i) => mesh.setColorAt(i, color.fromArray(rgb)));
        mesh.instanceMatrix.needsUpdate = true;
        if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
        mesh.frustumCulled = false;
        return place(mesh, node);
    }
    if (node.type === "light") {
        const { kind, color, intensity, distance, decay } = node.light;
        return kind === "hemisphere"
            ? new HemisphereLight(color, "#3a3328", intensity)
            : new PointLight(color, intensity, distance, decay);
    }
    if (node.type === "sprite") {
        const sprite = new Sprite(new SpriteMaterial({ map: labelTexture(node.text) }));
        return place(sprite, node);
    }
    if (node.type === "model") {
        const entry = modelFor(node.hash, node.part ?? 0);
        const group = new Group();
        if (entry.group) group.add(entry.group);
        return place(group, node);
    }
    throw new Error(`template_missing: the page cannot draw a ${node.type}`);
};

/** The tree as three objects, without a renderer: what `paintCatalogue` adds to its scene. */
export const buildCatalogue = (nodes) => {
    const group = new Group();
    for (const node of nodes) group.add(build(node));
    return group;
};

/**
 * Draws one catalogue shot: the manifest's background and camera, the stage lights every template
 * gets, and the tree. The models are loaded before anything is drawn, like the composition's
 * `delayRender`, so a screenshot never catches the frame without them.
 */
export const paintCatalogue = async (app, { shot, progress = 0, ms = 0, box }) => {
    // The shot's picture box, as `useTemplateBox()` gives the composition: portrait keeps the 1180px
    // picture area, landscape the 70% box.
    const width = Math.round(box.width);
    const height = Math.round(box.height);
    const frame = catalogueFrame({
        template: shot.template,
        params: shot.params ?? {},
        camera: shot.camera,
        progress,
        seed: shot.seed ?? 0,
        models: shot.models ?? [],
    });
    const hashes = modelHashesOf(frame.nodes);
    await Promise.all(hashes.map(([hash, part]) => modelFor(hash, part).ready));
    for (const [hash, part] of hashes) modelFor(hash, part).pose(ms / 1000);
    const canvas = app.renderer.domElement;
    canvas.style.inset = "auto";
    canvas.style.top = `${box.top}px`;
    canvas.style.left = `${box.left}px`;
    canvas.style.width = `${box.width}px`;
    canvas.style.height = `${box.height}px`;
    app.renderer.setSize(width, height, false);
    app.scene.background = new Color(frame.background);
    const last = [...app.scene.children];
    app.scene.remove(...last);
    // The stage lights every template gets, from `three/common/Stage.tsx`.
    const key = new DirectionalLight("#fff1da", 2.2);
    key.position.set(-6, 8, 6);
    const fill = new DirectionalLight("#9bb8ff", 0.6);
    fill.position.set(6, -2, -5);
    app.scene.add(new HemisphereLight("#dcebff", "#3a3328", 1.1), key, fill);
    app.scene.add(buildCatalogue(frame.nodes));
    const camera = new PerspectiveCamera(frame.pose.fov, width / height, 0.1, 400);
    applyPose(camera, frame.pose);
    app.scene.updateMatrixWorld(true);
    app.renderer.render(app.scene, camera);
    last.forEach(discard);
    return modelsReady();
};

/** Whether a `template` id is one of the catalogue's, so the page draws it as one. */
export const isCatalogueShot = (template) => !!catalogueManifest(template);
