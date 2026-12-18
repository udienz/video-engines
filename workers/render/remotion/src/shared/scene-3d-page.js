// The HyperFrames page's 3D layer: takes the graph `scene-3d-build.js` builds and draws it on a
// canvas with WebGL, loading the bundle's verified images as textures.
//
// It is a thin adapter on purpose. Nothing about a scene lives here — the semantics come from
// `scene-3d.js` (the same module the Remotion compositions import) and the graph from
// `scene-3d-build.js`. This file only knows how to turn a group into pixels and how to wait for a
// texture, which is all the page needs and all it should decide.
import {
    AmbientLight, CanvasTexture, Color, DirectionalLight, DoubleSide, Mesh, MeshStandardMaterial,
    PlaneGeometry, Scene as ThreeScene, WebGLRenderer,
} from "three";
import { composeFrame } from "./scene-3d-build.js";

const digests = new Map();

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
        const texture = new CanvasTexture(await createImageBitmap(new Blob([bytes])));
        texture.needsUpdate = true;
        entry.texture = texture;
        return texture;
    })();
    return null;
};

/** Resolves once every image the frames so far asked for has arrived, or rejects as Remotion does. */
export const ready = () => Promise.all([...digests.values()].map((entry) => entry.ready));

export class Scene3D {
    constructor(canvas, width, height) {
        this.renderer = new WebGLRenderer({canvas, antialias: true, alpha: false});
        this.renderer.setPixelRatio(1);
        this.renderer.setSize(width, height, false);
        this.scene = new ThreeScene();
        this.ambient = new AmbientLight(0xffffff, 1.0);
        this.directional = new DirectionalLight(0xffffff, 2.0);
        this.directional.position.set(4, 10, 8);
    }

    /** The canvas is sized by the layout box, so a resize is a new render size. */
    resize(width, height) {
        this.renderer.setSize(width, height, false);
    }

    paint({shot, ms, duration, cues, assets, width, height}) {
        const frame = composeFrame({
            scene: shot.params,
            ms,
            duration,
            cues,
            assets,
            width,
            height,
            pick: textureOf,
            createCanvas: () => document.createElement("canvas"),
        });
        this.scene.background = new Color(frame.background);
        for (const child of [...this.scene.children]) this.scene.remove(child);
        if (!frame.flat) this.scene.add(this.ambient, this.directional);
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
        return ready();
    }
}
