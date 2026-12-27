// The studio a compose@2 scene of registered models stands in (`params.stage`): image based light,
// a key light that casts shadows, a floor that shows only the shadow, and the scene's own picture
// out of focus behind it. Both renderers call this module, so a model looks the same in both.
import {
    CanvasTexture, DirectionalLight, Group, HemisphereLight, Mesh, PCFShadowMap, PlaneGeometry,
    PMREMGenerator, ShadowMaterial, SRGBColorSpace,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

export const ENVIRONMENT_INTENSITY = 0.75;
const BACKDROP_EDGE = 480;

const environments = new WeakMap();

/** The light a material reflects. Built once per renderer; it needs no file and no network. */
const environmentOf = (renderer) => {
    if (!environments.has(renderer)) {
        const generator = new PMREMGenerator(renderer);
        environments.set(renderer, generator.fromScene(new RoomEnvironment(), 0.04).texture);
        generator.dispose();
    }
    return environments.get(renderer);
};

/** Turn a three scene into the studio. The caller adds `stageLights` and the models. */
export const dressScene = (renderer, scene) => {
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = PCFShadowMap;
    scene.environment = environmentOf(renderer);
    scene.environmentIntensity = ENVIRONMENT_INTENSITY;
};

/** Undo `dressScene`, for a renderer that draws other scenes after this one. */
export const undressScene = (renderer, scene) => {
    renderer.shadowMap.enabled = false;
    scene.environment = null;
};

/** The key, rim and fill lights, and the floor that catches the shadow. */
export const stageLights = (stage) => {
    const group = new Group();
    const key = new DirectionalLight("#fff3e2", 2.4);
    key.position.set(5, 9, 8);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    key.shadow.bias = -0.0004;
    key.shadow.normalBias = 0.02;
    key.shadow.radius = 5;
    Object.assign(key.shadow.camera, {left: -8, right: 8, top: 8, bottom: -8, near: 0.5, far: 40});
    const rim = new DirectionalLight("#bcd3ff", 1.5);
    rim.position.set(-6, 5, -7);
    group.add(key, rim, new HemisphereLight("#e8f0ff", "#4a4038", 0.5));
    if (stage.floor !== undefined) {
        const floor = new Mesh(new PlaneGeometry(60, 60), new ShadowMaterial({opacity: 0.38}));
        floor.rotation.x = -Math.PI / 2;
        floor.position.y = stage.floor;
        floor.receiveShadow = true;
        group.add(floor);
    }
    return group;
};

/** Every mesh of a model casts a shadow, on itself too: that is what shows its relief. */
export const castShadows = (model) => {
    model.traverse((child) => {
        if (child.isMesh) child.castShadow = child.receiveShadow = true;
    });
    return model;
};

/**
 * The scene's picture cut to the shape of the frame: out of focus and darker behind the models, or
 * sharp when it is all the frame shows because a model could not be drawn.
 */
export const pictureTexture = (image, width, height, createCanvas, sharp = false) => {
    const canvas = createCanvas();
    const ratio = sharp ? 1 : BACKDROP_EDGE / Math.max(width, height);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    const bleed = sharp ? 0 : 24;  // the blur would otherwise fade to black at the edges
    const scale = Math.max(
        (canvas.width + 2 * bleed) / image.width, (canvas.height + 2 * bleed) / image.height,
    );
    const w = image.width * scale, h = image.height * scale;
    if (!sharp) ctx.filter = "blur(9px) brightness(0.62) saturate(0.85)";
    ctx.drawImage(image, (canvas.width - w) / 2, (canvas.height - h) / 2, w, h);
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    return texture;
};

/**
 * The texture of an image as it is stored, for a plane that shows it upright. WebGL ignores
 * `flipY` for an ImageBitmap, so the texture turns its own coordinates; the bitmap stays upright
 * for `pictureTexture`. Its alpha is straight: decode it with `premultiplyAlpha: "none"`.
 */
export const imageTexture = (bitmap) => {
    const texture = new CanvasTexture(bitmap);
    texture.flipY = false;
    texture.repeat.y = -1;
    texture.offset.y = 1;
    texture.colorSpace = SRGBColorSpace;
    return texture;
};
