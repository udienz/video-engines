// The HyperFrames page's 2.5D story layer: the landscape `prototype/ChaseScene.tsx` draws with three
// on a 360x640 canvas, and the SVG overlay (its `Runner`, the sparkles and trees, or all of
// `Toba.tsx`) on top of it.
//
// Everything the picture is made of comes from `scene-story.js`, which is also what
// `scene-story.test.mjs` holds against the recorded components: this file only knows how to turn a
// recorded tree into three objects and markup into DOM, which is all a page should decide.
import {
    BoxGeometry, Color, ConeGeometry, CylinderGeometry, DodecahedronGeometry, DirectionalLight,
    DoubleSide, Fog, Group, HemisphereLight, Mesh, MeshStandardMaterial, PerspectiveCamera,
    PlaneGeometry, Scene as ThreeScene, WebGLRenderer,
} from "three";
import {landscapeTree, overlaySvg, storyCamera, storyClock, tobaSvg} from "./scene-story.js";

const GEOMETRY = {
    coneGeometry: (args) => new ConeGeometry(...args),
    boxGeometry: (args) => new BoxGeometry(...args),
    planeGeometry: (args) => new PlaneGeometry(...args),
    cylinderGeometry: (args) => new CylinderGeometry(...args),
    dodecahedronGeometry: (args) => new DodecahedronGeometry(...args),
};

const place = (object, props) => {
    if (props.position) object.position.set(...props.position);
    if (props.rotation) object.rotation.set(...props.rotation);
    if (props.scale) object.scale.set(...props.scale);
    return object;
};

/** One recorded tree node as a three object (or a geometry / material its mesh takes). */
const build = (node) => {
    const {element, props = {}, args, children = []} = node;
    if (element === "meshStandardMaterial") {
        return new MeshStandardMaterial({color: props.color, side: DoubleSide});
    }
    if (GEOMETRY[element]) return GEOMETRY[element](args ?? props.args ?? []);
    if (element === "mesh") {
        const [geometry, material] = children.map(build);
        return place(new Mesh(geometry, material), props);
    }
    if (element === "group") {
        const group = place(new Group(), props);
        for (const child of children) group.add(build(child));
        return group;
    }
    if (element === "hemisphereLight") return new HemisphereLight(...(args ?? props.args ?? []));
    if (element === "directionalLight") {
        const light = new DirectionalLight(0xffffff, props.intensity);
        return place(light, props);
    }
    throw new Error(`story.unknown: ${element}`);
};

export class StoryPage {
    constructor(canvas, overlay) {
        this.canvas = canvas;
        this.overlay = overlay;
        this.renderer = new WebGLRenderer({canvas, antialias: true, alpha: false, preserveDrawingBuffer: true});
        this.camera = new PerspectiveCamera(51, 360 / 640, 0.1, 400);
    }

    /**
     * One frame of `story-run@1`: the landscape at `travel` under the tracking camera, with the
     * characters drawn over it. `plan` is the shot itself (its `environment` and per-actor actions)
     * and `cues` are the scene's own sentence cues, in scene frames, as `ChaseBundle` passes them.
     */
    paintLandscape({fields, travel}) {
        const scene = new ThreeScene();
        let background = null;
        for (const node of landscapeTree(travel, fields)) {
            if (node.element === "color") { background = new Color(node.props.args[0]); continue; }
            if (node.element === "fog") {
                const [color, near, far] = node.props.args;
                scene.fog = new Fog(color, near, far);
                continue;
            }
            scene.add(build(node));
        }
        scene.background = background;
        const camera = storyCamera(travel);
        this.camera.fov = camera.fov;
        this.camera.position.set(...camera.position);
        this.camera.updateProjectionMatrix();
        this.camera.updateMatrixWorld(true);
        scene.updateMatrixWorld(true);
        this.renderer.render(scene, this.camera);
    }

    /** The characters of a chase scene, frame by frame: what `Chase` puts over its canvas. */
    paintChase({plan, cues, frame, frames, fps}) {
        const {t} = storyClock({frame, frames});
        const fields = plan.environment === "rice-fields";
        const travel = fields ? t * 0.35 : t;
        this.paintLandscape({fields, travel});
        this.overlay.innerHTML = overlaySvg({plan, cues, frame, fps, t, travel});
    }

    /** A `story-run@1` scene whose plan is the 2.5D one: SVG only, no canvas. */
    paintToba({plan, cues, frame, frames}) {
        this.overlay.innerHTML = tobaSvg({plan, cues, frame, frames});
    }
}
