// The scene graph of a declarative 3D shot (compose@1, compose@2), built with three only: no WebGL,
// no DOM. The HyperFrames page renders what this returns (`scene-3d-page.js`), and the node test
// (`scene-3d-build.test.mjs`) checks the graph against the states the Remotion compositions draw.
//
// Every rule here has a twin in `workers/render/remotion/src/three/compose/ComposeScene.tsx`; the
// numbers come from that file, the motion comes from the shared `scene-3d.js`. Where this file
// cannot reach parity it says so by name instead of drawing something else: a `model` object is a
// GLB, drawn only when the caller supplies a loader for the bundle's verified bytes (`models`), and
// named `glb` otherwise (the declaration is the authority, not what this module hoped for).
import {
    BoxGeometry, CapsuleGeometry, CanvasTexture, CircleGeometry, ConeGeometry, CylinderGeometry,
    DoubleSide, EdgesGeometry, Group, LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial,
    MeshStandardMaterial, OrthographicCamera, PerspectiveCamera, PlaneGeometry, Quaternion, Shape,
    ShapeGeometry, SphereGeometry, Sprite, SpriteMaterial, SRGBColorSpace, TorusGeometry, Vector3,
} from "three";
import {
    actionAt, applyPose, bendAt, eased, figurePose, labelHalo, partTransforms, poseAt, sceneStateAt,
} from "./scene-3d.js";
import { rigStateAt } from "./scene-3d-rig.js";

/** The digest of the GLB an object is drawn with: a model, or a figure with a registered rig. */
const digestIn = (object) => (object.kind === "model" ? object.model : object.rig);

/**
 * The gap names of one validated compose scene: empty when the page draws all of it.
 * `loadsModels` is whether the caller can turn a content addressed GLB into a group; without it a
 * `model` object cannot be drawn and the shot stays the named gap `glb`.
 */
export const composeGaps = (scene, loadsModels = false) => {
    const missing = [];
    if (loadsModels) return missing;
    for (const object of scene.objects ?? []) {
        if (digestIn(object) && !missing.includes("glb")) missing.push("glb");
    }
    return missing;
};

/** Whether a scene names any GLB, so the page knows what to load before it draws a frame. */
export const modelHashes = (scene) => [
    ...new Set((scene.objects ?? []).filter((o) => o.kind === "model").map((o) => o.model)),
];

/** The rigged models of a scene's figures, loaded with their skeleton and clips. */
export const rigHashes = (scene) => [
    ...new Set((scene.objects ?? []).map((o) => o.rig).filter(Boolean)),
];

const line = (a, b) => {
    const start = new Vector3(...a), end = new Vector3(...b);
    const difference = end.clone().sub(start);
    return {
        length: difference.length(),
        center: start.clone().lerp(end, 0.5),
        rotation: new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), difference.normalize()),
    };
};

const geometry = (o, flat) => {
    const segments = o.segments ?? 1;
    switch (o.kind) {
        case "box": return new BoxGeometry(...o.size, 1, segments, 1);
        case "sphere": return flat ? new CircleGeometry(o.radius, 32) : new SphereGeometry(o.radius, 24, 16);
        case "cylinder": return new CylinderGeometry(o.radius_top, o.radius_bottom, o.height, 24, segments);
        case "cone": return new ConeGeometry(o.radius, o.height, 24);
        case "torus": return new TorusGeometry(o.radius, o.tube, 12, 32);
        case "capsule": return new CapsuleGeometry(o.radius, o.height, segments, 16);
        case "plane":
        case "rect": return new PlaneGeometry(o.size[0], o.size[1]);
        case "circle": return new CircleGeometry(o.radius, 32);
        case "ellipse": return new CircleGeometry(1, 32).scale(o.radius[0], o.radius[1], 1);
        case "polygon": {
            const shape = new Shape();
            const [first, ...rest] = o.points;
            shape.moveTo(...first);
            rest.forEach((point) => shape.lineTo(...point));
            shape.closePath();
            return new ShapeGeometry(shape);
        }
        default: return new BoxGeometry(1, 1, 1);
    }
};

const material = (flat, color, opacity) => {
    const options = {
        color, transparent: opacity < 1, opacity, depthWrite: opacity === 1, side: DoubleSide,
    };
    return flat ? new MeshBasicMaterial(options) : new MeshStandardMaterial(options);
};

/** The same bend the Remotion geometry applies: displace x and z by the object's height fraction. */
const bent = (base, bend) => {
    const mesh = base.clone();
    base.computeBoundingBox();
    const box = base.boundingBox;
    const vertices = mesh.getAttribute("position");
    for (let i = 0; i < vertices.count; i++) {
        const fraction = (vertices.getY(i) - box.min.y) / (box.max.y - box.min.y);
        const [dx, , dz] = bendAt(bend, fraction);
        vertices.setX(i, vertices.getX(i) + dx);
        vertices.setZ(i, vertices.getZ(i) + dz);
    }
    mesh.computeVertexNormals();
    return mesh;
};

const shapeView = (obj, state, flat) => {
    const base = geometry(obj, flat);
    const drawn = state.bend.length ? bent(base, state.bend) : base;
    const group = new Group();
    group.add(new Mesh(drawn, material(flat, state.color, state.opacity)));
    if (obj.edges) {
        group.add(new LineSegments(new EdgesGeometry(drawn), new LineBasicMaterial({ color: state.color })));
    }
    return group;
};

/**
 * A label: a canvas texture drawn with the same font and metrics the Remotion camera sees.
 * `createCanvas` is passed in so this module stays free of the DOM.
 */
const labelView = (obj, opacity, color, createCanvas) => {
    let texture = null;
    if (createCanvas) {
        const canvas = createCanvas();
        const ctx = canvas.getContext("2d");
        ctx.font = "48px sans-serif";
        canvas.width = Math.ceil(ctx.measureText(obj.text).width + 16);
        canvas.height = 64;
        ctx.font = "48px sans-serif";
        ctx.fillStyle = color;
        ctx.textBaseline = "middle";
        ctx.lineJoin = "round";
        ctx.lineWidth = 8;
        ctx.strokeStyle = labelHalo(color);
        ctx.strokeText(obj.text, 8, 32);
        ctx.fillText(obj.text, 8, 32);
        texture = new CanvasTexture(canvas);
        texture.colorSpace = SRGBColorSpace;
    }
    const sprite = new Sprite(new SpriteMaterial({
        map: texture, transparent: true, opacity, depthWrite: false, toneMapped: false,
    }));
    const width = texture ? texture.image.width : 64;
    sprite.scale.set(obj.font_size * width / 64, obj.font_size, 1);
    return sprite;
};

/**
 * Free what one frame built. The graph is rebuilt for every frame, so without this a long scene
 * fills the browser until it is killed. What `userData.kept` marks is shared by later frames: a
 * loaded model, a person, a verified image. Call it after the next frame is drawn, so the compiled
 * shaders both frames use stay in use.
 */
export const discard = (object) => {
    if (object.userData.kept) return;
    // Every sprite shares one geometry inside three.
    if (!object.isSprite) object.geometry?.dispose();
    for (const own of [object.material ?? []].flat()) {
        if (own.map && !own.map.userData.kept) own.map.dispose();
        own.dispose();
    }
    object.children.forEach(discard);
};

/**
 * One verified image on a plane whose origin follows the part's anchor. `pick(digest)` returns the
 * texture for a content address, or null while it loads: an image is only ever drawn from the
 * bundle's own bytes.
 */
const spritePlane = (file, size, anchor, opacity, tint, order, pick) => {
    const texture = file ? pick(file) : null;
    // Remotion draws nothing until the verified texture has arrived (`if (!texture) return null`),
    // so a frame never shows a white plane where an image belongs.
    if (file && !texture) return null;
    const [w, h] = size;
    const mesh = new Mesh(
        new PlaneGeometry(w, h),
        new MeshBasicMaterial({
            map: texture, color: tint ?? "#ffffff", transparent: true, opacity,
            depthWrite: false, alphaTest: 0.01, toneMapped: false,
        }),
    );
    mesh.position.set((0.5 - anchor[0]) * w, (0.5 - anchor[1]) * h, 0);
    mesh.renderOrder = order ?? 0;
    return mesh;
};

/** The parts of a compose@2 character, nested the way their `parent` fields nest them. */
const characterView = (character, assets, opacity, order, pick, action) => {
    const transforms = partTransforms(character, action?.name, action?.progress ?? 0);
    const root = new Group();
    const build = (parent, holder) => {
        for (const part of character.parts.filter((item) => item.parent === parent)) {
            const transform = transforms.get(part.id);
            const group = new Group();
            group.userData.part = part.id;
            group.position.set(transform.position[0], transform.position[1], 0);
            group.rotation.z = transform.rotation * Math.PI / 180;
            group.scale.setScalar(transform.scale);
            const plane = spritePlane(assets[part.image], part.size, part.anchor ?? [0.5, 0.5],
                opacity, undefined, order, pick);
            if (plane) group.add(plane);
            holder.add(group);
            build(part.id, group);
        }
    };
    build(undefined, root);
    return root;
};

const figureView = (obj, state, flat) => {
    const group = new Group();
    const facing = obj.facing === "left" ? -1 : 1;
    group.scale.set(obj.height * facing, obj.height, obj.height);
    figurePose(obj.body, obj.palette, obj.face, obj.accessory, state.action?.name, state.action?.seconds)
        .forEach((part) => {
            const rod = part.to && line(part.from, part.to);
            const mesh = new Mesh(
                rod ? new CylinderGeometry(part.size[0], part.size[0], rod.length, 10)
                    : part.kind === "box" ? new BoxGeometry() : new SphereGeometry(1, 16, 12),
                material(flat, part.color, state.opacity),
            );
            if (rod) {
                mesh.position.copy(rod.center);
                mesh.quaternion.copy(rod.rotation);
            } else {
                mesh.position.set(...part.from);
                mesh.scale.set(...part.size);
            }
            group.add(mesh);
        });
    return group;
};

const segmentView = (obj, flat, state) => {
    const group = new Group();
    const segment = line(obj.from, obj.to);
    const body = new Mesh(
        new CylinderGeometry(obj.width / 2, obj.width / 2, segment.length, 10),
        material(flat, state.color, state.opacity),
    );
    body.position.copy(segment.center);
    body.quaternion.copy(segment.rotation);
    group.add(body);
    if (obj.kind === "arrow") {
        const head = new Mesh(
            new ConeGeometry(obj.width * 1.5, obj.width * 4, 12),
            material(flat, state.color, state.opacity),
        );
        head.position.set(...obj.to);
        head.quaternion.copy(segment.rotation);
        group.add(head);
    }
    return group;
};

/** One object's own node: Remotion wraps every object in a group that carries its matrix. */
const holder = (...children) => {
    const group = new Group();
    for (const child of children) if (child) group.add(child);
    return group;
};

const objectView = (obj, state, flat, assets, action, pick, createCanvas, models) => {
    if (obj.kind === "sprite") {
        return holder(spritePlane(assets[obj.asset], obj.size, obj.anchor ?? [0.5, 0.5],
            state.opacity, obj.tint, obj.layer, pick));
    }
    if (obj.kind === "character") {
        return holder(characterView(obj, assets, state.opacity, obj.layer, pick, action));
    }
    if (obj.kind === "label") return holder(labelView(obj, state.opacity, state.color, createCanvas));
    if (obj.kind === "figure") return holder(figureView(obj, state, flat));
    if (obj.kind === "model") {
        // Both catalogue loaders normalize the bounding diagonal to four world units.
        const model = models?.(obj.model);
        if (!model) return holder();
        // The outer node receives the motion matrix. Scale a separate child so the
        // matrix cannot overwrite the scalar size or reparent another instance.
        const group = holder(model.clone(true));
        group.scale.setScalar(obj.size / 4);
        return holder(group);
    }
    if (["line", "rod", "arrow"].includes(obj.kind)) return holder(segmentView(obj, flat, state));
    return holder(shapeView(obj, state, flat));
};

/** The camera of a compose scene at `progress` (0..1), exactly as ComposeScene frames it. */
export const cameraFor = (scene, progress, width, height) => {
    const flat = scene.projection === "flat";
    const aspect = width / height;
    if (flat) {
        const camera = new OrthographicCamera(-5 * aspect, 5 * aspect, 5, -5, 0.1, 400);
        const spec = scene.camera;
        const k = eased(progress, spec?.ease ?? "smooth");
        const from = spec?.from ?? {}, to = spec?.move === "static" ? from : spec?.to ?? from;
        const [x, y] = from.center ?? [0, 0];
        const [tx, ty] = to.center ?? [x, y];
        camera.position.set(x + (tx - x) * k, y + (ty - y) * k, 20);
        camera.zoom = (from.zoom ?? 1) + ((to.zoom ?? from.zoom ?? 1) - (from.zoom ?? 1)) * k;
        camera.updateProjectionMatrix();
        camera.updateMatrixWorld();
        return camera;
    }
    const lateral = Math.max(5, ...scene.objects.map((o) => Math.abs(o.position[0]) + 3));
    const vertical = Math.max(5, ...scene.objects.map((o) => Math.abs(o.position[1]) + 3));
    const camera = new PerspectiveCamera(45, aspect, 0.1, 400);
    const fallback = {
        move: "static", from: {
            pos: [0, 0, scene.projection === "layered" ? 12 : 2.8 * Math.max(lateral / aspect, vertical)],
            target: [0, 0, 0], fov: 45,
        },
    };
    applyPose(camera, poseAt(scene.camera, fallback, progress));
    return camera;
};

/**
 * One frame of a compose scene: the group the page renders and the camera it renders with.
 * Rebuilt per frame, like the Remotion composition rebuilds its elements; `pick(digest)` supplies
 * textures from verified bundle bytes.
 */
export function composeFrame({
    scene, ms, duration, cues = [], assets = {}, width, height, pick = () => null, createCanvas,
    models = null, rigs = null,
}) {
    const flat = scene.projection === "flat";
    const states = sceneStateAt(scene, ms, cues, duration);
    const root = new Group();
    for (const object of scene.objects) {
        const state = states.get(object.id);
        const action = actionAt(scene.motions, object.id, ms, cues, duration);
        const person = object.rig ? rigs?.(object) : null;
        person?.pose(rigStateAt(scene, object.id, ms, cues, duration, person.lengths), state.opacity);
        const view = object.rig
            ? holder(person?.group)
            : objectView(object, state, flat, assets, action, pick, createCanvas, models);
        view.matrixAutoUpdate = false;
        view.matrix.copy(state.matrix);
        view.matrixWorldNeedsUpdate = true;
        root.add(view);
    }
    const progress = Math.max(0, Math.min(1, ms / Math.max(1, duration)));
    return {
        root,
        camera: cameraFor(scene, progress, width, height),
        flat,
        // A flat scene is unlit, but a person made of facets needs the lights to have a shape.
        lit: !flat || rigHashes(scene).length > 0,
        background: scene.background,
        ground: scene.ground ?? null,
    };
}
