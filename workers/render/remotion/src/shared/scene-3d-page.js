// The HyperFrames page's 3D layer: takes the graph `scene-3d-build.js` builds and draws it on a
// canvas with WebGL, loading the bundle's verified images as textures.
//
// It is a thin adapter on purpose. Nothing about a scene lives here — the semantics come from
// `scene-3d.js` (the same module the Remotion compositions import) and the graph from
// `scene-3d-build.js`. This file only knows how to turn a group into pixels and how to wait for a
// texture, which is all the page needs and all it should decide.
import {
    ACESFilmicToneMapping, AmbientLight, Color, DirectionalLight, DoubleSide, Group,
    LoadingManager, Mesh, MeshStandardMaterial, PerspectiveCamera, PlaneGeometry,
    Scene as ThreeScene, WebGLRenderer,
} from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { clipSecondsAt } from "./scene-3d.js";
import { composeFrame, discard, modelHashes, rigHashes } from "./scene-3d-build.js";
import { isCatalogueShot, modelFor, paintCatalogue } from "./scene-3d-catalogue-page.js";
import { castShadows, dressScene, imageTexture, pictureTexture, stageLights, undressScene } from "./scene-3d-stage.js";
import { prepareRig, rigInstance } from "./scene-3d-rig.js";
import { loadLabelFont } from "./scene-3d-label-font.js";

const digests = new Map();
const models = new Map();

const digestOf = async (bytes) => {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest), (x) => x.toString(16).padStart(2, "0")).join("");
};

/**
 * The texture of one content addressed image, or null while it loads. A file whose bytes do not
 * hash to the digest its scene names is refused (`asset.integrity`): a frame can only show
 * registered bytes, exactly as the Remotion renderer refuses it.
 */
const textureOf = (file) => {
    const digest = file.split("/").pop().split(".")[0];
    const known = digests.get(digest);
    if (known) return known.texture;
    const entry = {texture: null};
    digests.set(digest, entry);
    entry.ready = (async () => {
        const response = await fetch(file);
        if (!response.ok) throw new Error("asset.missing: rebuild the asset bundle");
        const bytes = await response.arrayBuffer();
        if ((await digestOf(bytes)) !== digest) {
            throw new Error("asset.integrity: restore the registered bytes");
        }
        const texture = imageTexture(
            await createImageBitmap(new Blob([bytes]), {premultiplyAlpha: "none"}),
        );
        texture.needsUpdate = true;
        texture.userData.kept = true;
        entry.texture = texture;
        return texture;
    })();
    return null;
};

/**
 * The group of one content addressed GLB, or null while it loads. A model is only ever read from the
 * bundle's own bytes and only ever hashed against the digest its scene names, which is what
 * `templates/model_showcase/index.tsx` does before it renders: a model may not fetch from anywhere.
 */
const modelOf = (hash) => {
    const known = models.get(hash);
    if (known) return known.group;
    const entry = {group: null};
    models.set(hash, entry);
    entry.ready = (async () => {
        if (!/^[a-f0-9]{64}$/.test(hash)) throw new Error("model.missing: select a verified asset");
        const response = await fetch("models/" + hash + ".glb");
        if (!response.ok) throw new Error("model.missing: rebuild the asset bundle");
        const bytes = await response.arrayBuffer();
        if ((await digestOf(bytes)) !== hash) throw new Error("model.integrity: restore the registered bytes");
        const manager = new LoadingManager();
        // Every resource a GLB names has to be inside it: a model may not reach the network.
        manager.setURLModifier((url) => {
            if (url.startsWith("blob:") || url.startsWith("data:")) return url;
            throw new Error("model.external: embed all resources");
        });
        const {scene, animations} = await new GLTFLoader(manager).parseAsync(bytes, "");
        entry.gltf = {scene, animations};
        const group = new Group();
        group.add(scene);
        entry.group = group;
        return group;
    })();
    return null;
};

/**
 * Resolves once every image and model the frames so far asked for has arrived, or rejects as the
 * Remotion render rejects: a frame is never screenshotted with a hole where an asset belongs.
 */
export const ready = () => Promise.all(
    [...digests.values(), ...models.values()].map((entry) => entry.ready),
);

const pictures = new Map();

/** The picture of a stage cut to the frame, once per size. */
const stagePicture = async (file, width, height, sharp) => {
    const key = [file, width, height, sharp].join(":");
    if (!pictures.has(key)) {
        textureOf(file);
        const {image} = await digests.get(file.split("/").pop().split(".")[0]).ready;
        pictures.set(key, pictureTexture(
            image, width, height, () => document.createElement("canvas"), sharp,
        ));
    }
    return pictures.get(key);
};

const lights = new Map();

/** The lights of a stage, kept between frames: each one owns a shadow map. */
const lightsOf = (stage) => {
    if (!lights.has(stage.floor)) {
        const group = stageLights(stage);
        group.userData.kept = true;
        lights.set(stage.floor, group);
    }
    return lights.get(stage.floor);
};

const people = new Map();

/** The posed model of one figure. A look is built once and posed again for every frame. */
const personOf = (object) => {
    const entry = models.get(object.rig);
    entry.rig ??= prepareRig(entry.gltf);
    const {id, rig, height, facing, accessory, palette, appearance} = object;
    const look = JSON.stringify([id, rig, height, facing, accessory, palette, appearance]);
    if (!people.has(look)) {
        const person = rigInstance(entry.rig, object);
        person.group.userData.kept = true;
        people.set(look, person);
    }
    return people.get(look);
};

/** The digest-checked group of one GLB, or null while it loads: the 3D catalogue measures it. */
export const verifiedModel = (hash) => modelOf(hash);
/** The clips the model itself carries, once it has arrived. */
export const modelClips = (hash) => models.get(hash)?.gltf?.animations ?? [];

/** Resolves once every model asked for so far has been verified and parsed. */
export const modelsReady = ready;

export class Scene3D {
    constructor(canvas, width, height) {
        this.renderer = new WebGLRenderer({canvas, antialias: true, alpha: false});
        this.renderer.setPixelRatio(1);
        this.renderer.setSize(width, height, false);
        // The same tone mapping the Remotion compositions get: @react-three/fiber sets
        // ACESFilmicToneMapping on the renderer it creates, so a frame drawn here matches the
        // frame the other renderer draws from the same light and material values.
        this.renderer.toneMapping = ACESFilmicToneMapping;
        this.scene = new ThreeScene();
        this.ambient = new AmbientLight(0xffffff, 1.0);
        this.directional = new DirectionalLight(0xffffff, 2.0);
        this.directional.position.set(4, 10, 8);
    }

    /** The canvas is sized by the layout box, so a resize is a new render size. */
    resize(width, height) {
        this.renderer.setSize(width, height, false);
    }

    /**
     * One frame at a time. The page paints frame 0 when it loads and again when the renderer seeks to
     * it, and two paints that wait for the same files would otherwise change one scene together.
     */
    paint(frame) {
        const turn = (this.turn ?? Promise.resolve()).then(() => this.draw(frame));
        this.turn = turn.catch(() => {});
        return turn;
    }

    async draw({shot, ms, duration, cues, assets, progress = 0, picture, width, height}) {
        await loadLabelFont();
        if (!shot.params?.stage) undressScene(this.renderer, this.scene);
        // A template from the 3D catalogue is its own picture, drawn in the shot's own box (the
        // composition's picture area), from the tree the catalogue module builds.
        if (isCatalogueShot(shot.template)) {
            return paintCatalogue(this, {
                shot, progress, ms, box: picture ?? {top: 0, left: 0, width, height},
            });
        }
        // A compose shot takes the whole frame, so the canvas goes back to it.
        this.renderer.domElement.style.cssText =
            "inset: 0; display: block; width: 100%; height: 100%;";
        // A model is geometry, not a texture: the graph cannot be built before it has arrived, or
        // the frame would be drawn without it. Every other asset is awaited after the render.
        const hashes = modelHashes(shot.params);
        // Match Remotion's centered, normalized Model(part=0), not raw GLB units.
        const stage = shot.params.stage;
        const file = stage?.picture && assets[stage.picture];
        try {
            await Promise.all(hashes.map((hash) => modelFor(hash, 0).ready));
        } catch (error) {
            // A stage has a picture of its own, so a model that cannot be drawn costs the scene its
            // model and not the video.
            if (!file) throw error;
            for (const hash of hashes) models.delete(hash);
            this.scene.remove(...this.scene.children);
            this.scene.background = await stagePicture(file, width, height, true);
            this.renderer.render(this.scene, new PerspectiveCamera());
            return ready();
        }
        for (const object of shot.params.objects.filter((item) => item.kind === "model")) {
            const model = modelFor(object.model, 0);
            model.pose(clipSecondsAt(
                shot.params.motions, object.id, ms, cues, duration, model.length,
            ));
        }
        await Promise.all(rigHashes(shot.params).map((hash) => {
            modelOf(hash);
            return models.get(hash).ready;
        }));
        const frame = composeFrame({
            scene: shot.params,
            ms,
            duration,
            cues,
            assets,
            width,
            height,
            pick: textureOf,
            models: (hash) => modelFor(hash, 0).group,
            rigs: personOf,
            createCanvas: () => document.createElement("canvas"),
        });
        this.scene.background = new Color(frame.background);
        const last = [...this.scene.children];
        this.scene.remove(...last);
        if (stage) {
            dressScene(this.renderer, this.scene);
            if (file) this.scene.background = await stagePicture(file, width, height, false);
            this.scene.add(lightsOf(stage));
            castShadows(frame.root);
        } else {
            if (frame.lit) this.scene.add(this.ambient, this.directional);
        }
        if (frame.ground) {
            const ground = new Mesh(
                new PlaneGeometry(120, 120),
                new MeshStandardMaterial({color: frame.ground.color, side: DoubleSide}),
            );
            ground.rotation.x = -Math.PI / 2;
            this.scene.add(ground);
        }
        this.scene.add(frame.root);
        this.scene.updateMatrixWorld(true);
        this.renderer.render(this.scene, frame.camera);
        if (stage && !this.warm) {
            // The first pass of a fresh context compiles the shadow programs before their maps exist
            // and leaves the backdrop out; the second one is complete.
            this.renderer.render(this.scene, frame.camera);
            this.warm = true;
        }
        last.forEach(discard);
        return ready();
    }
}
