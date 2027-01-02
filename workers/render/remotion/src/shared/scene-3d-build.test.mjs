// The HyperFrames 3D layer draws the same scene graph the frozen states describe.
//
// `scene-3d.golden.json` holds the object matrices the Remotion compositions draw for the six
// golden compose fixtures. This test builds the page's graph from the same scenes at the same
// moments and checks the matrices it puts on screen: if the graph places an object anywhere else,
// the page's picture differs from Remotion's, which is the whole thing E2 is about. Geometry and
// material choices are checked too — a bent primitive keeps its bend, a labelled shot keeps its
// sprite, and a GLB the page cannot load is named as a gap rather than drawn as a box.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {BoxGeometry, Group, Mesh, MeshBasicMaterial, SRGBColorSpace, Texture, Vector2} from "three";
import {composeFrame, composeGaps, discard, modelHashes} from "./scene-3d-build.js";
import {imageTexture} from "./scene-3d-stage.js";

const golden = JSON.parse(readFileSync(new URL("./scene-3d.golden.json", import.meta.url), "utf8"));
const round = (v) => Number(v.toFixed(9));
const matrices = (group) => group.matrix.elements.map(round);

const draw = (scene, ms, duration, createCanvas) =>
    composeFrame({
        scene,
        ms,
        duration,
        cues: [{start: 0, end: duration / 2}, {start: duration / 2, end: duration}],
        assets: {},
        width: 1080,
        height: 1920,
        pick: () => null,
        createCanvas,
    });

// A canvas stand-in: the label measures its text before it sizes its sprite, and that measurement
// is the only thing the label rule asks of the DOM.
const fakeCanvas = () => ({
    width: 0,
    height: 0,
    getContext: () => ({font: "", fillStyle: "", strokeStyle: "", lineWidth: 0, textBaseline: "",
        measureText: (text) => ({width: 7 * text.length}),
        beginPath: () => undefined, roundRect: () => undefined, fill: () => undefined,
        stroke: () => undefined, fillText: () => undefined}),
});

test("every object of every golden scene lands where Remotion puts it", () => {
    for (const expected of golden.scenes) {
        const duration = (expected.shotFrames / expected.fps) * 1000;
        for (const state of expected.states) {
            const frame = draw(expected.params, state.ms, duration);
            const views = new Map(
                frame.root.children.map((view, index) => [expected.params.objects[index].id, view]),
            );
            assert.equal(views.size, Object.keys(state.objects).length, `${expected.id} object count`);
            for (const [id, wanted] of Object.entries(state.objects)) {
                const view = views.get(id);
                assert.ok(view, `${expected.id}: ${id} missing from the page`);
                assert.deepEqual(matrices(view), wanted.matrix.map(round), `${expected.id}: ${id} moved`);
                const opacity = view.material?.opacity ?? view.children[0]?.material?.opacity;
                if (typeof opacity === "number") {
                    assert.equal(round(opacity), round(wanted.opacity), `${expected.id}: ${id} opacity`);
                }
            }
        }
    }
});

test("a compose scene is drawn with the camera the same rule frames", () => {
    for (const expected of golden.scenes) {
        const duration = (expected.shotFrames / expected.fps) * 1000;
        for (const state of expected.states) {
            const frame = draw(expected.params, state.ms, duration);
            const progress = Math.min(1, state.ms / duration);
            const camera = frame.camera;
            assert.equal(camera.isOrthographicCamera === true, expected.params.projection === "flat");
            if (expected.params.projection === "flat") {
                assert.equal(round(camera.position.z), 20);
            } else {
                assert.ok(camera.position.length() > 0, `${expected.id}: camera at the origin`);
            }
            assert.ok(progress >= 0 && progress <= 1);
        }
    }
});

test("a bent primitive keeps its bend, and a label keeps its sprite", () => {
    // The fixture with a `bend` motion is the wave/assembly family; build one directly so the test
    // does not depend on which fixture happens to carry it.
    const scene = {
        projection: "perspective",
        background: "#0b1220",
        objects: [
            {id: "kawat", kind: "cylinder", radius_top: 0.1, radius_bottom: 0.1, height: 3,
                position: [0, 0, 0], rotation: [0, 0, 0], scale: 1, opacity: 1, color: "#2bb3a3",
                edges: false, segments: 12},
            {id: "teks", kind: "label", position: [1, 0, 0], rotation: [0, 0, 0], scale: 1,
                opacity: 1, color: "#ffffff", edges: false, text: "Kloroplas dan membran", font_size: 0.4},
        ],
        motions: [{type: "bend", target: "kawat", axis: "x", amplitude: 0.6, period_s: 2,
            phase_deg: 0, damping: 0, profile: "quadratic", t: [0, 1]}],
    };
    const frame = draw(scene, 1000, 2000, fakeCanvas);
    const bent = frame.root.children[0].children[0].children[0];
    const positions = bent.geometry.getAttribute("position");
    const xs = Array.from({length: positions.count}, (_, i) => positions.getX(i));
    assert.ok(Math.max(...xs) - Math.min(...xs) > 0.05, "the bent mesh is not displaced");
    const label = frame.root.children[1].children[0];
    assert.equal(label.isSprite, true);
    // The sprite is as wide as its measured text (7 px per character here) over the 64 px font box.
    const measured = Math.ceil(7 * "Kloroplas dan membran".length + 16);
    assert.equal(round(label.scale.x), round(0.4 * measured / 64));
    assert.equal(round(label.scale.y), 0.4);
});

test("what the page cannot draw is named, not drawn as something else", () => {
    const glb = {projection: "perspective", background: "#000", objects: [
        {id: "m", kind: "model", model: "molymod", size: 1, position: [0, 0, 0],
            rotation: [0, 0, 0], scale: 1, opacity: 1, edges: false},
    ], motions: []};
    assert.deepEqual(composeGaps(glb), ["glb"]);
    // A page that carries three's loader draws it: the gap is the missing loader, not the object.
    assert.deepEqual(composeGaps(glb, true), []);
    assert.deepEqual(composeGaps({objects: [{kind: "box"}], motions: []}), []);
});

test("a model object is one group, scaled by its size, holding the loaded GLB", () => {
    const scene = {
        projection: "perspective",
        background: "#000",
        objects: [{id: "m", kind: "model", model: "a".repeat(64), size: 2,
            position: [1, 0, 0], rotation: [0, 0, 0], scale: 1, opacity: 1}],
        motions: [],
    };
    const loaded = new Group();
    loaded.scale.setScalar(4); // modelFor normalizes a unit-diagonal mesh to four units.
    let asked = null;
    const frame = composeFrame({
        scene, ms: 0, duration: 1000, width: 720, height: 1280,
        models: (hash) => { asked = hash; return loaded; },
    });
    const group = frame.root.children[0];
    assert.equal(asked, "a".repeat(64));
    frame.root.updateMatrixWorld(true);
    const instance = group.children[0].children[0];
    assert.notEqual(instance, loaded);
    assert.equal(loaded.parent, null);
    assert.deepEqual(instance.matrixWorld.elements.slice(0, 3), [2, 0, 0]);
    assert.equal(instance.matrixWorld.elements[12], 1);
    // Without a loader the model is not drawn at all, and the shot is a named gap instead.
    const bare = composeFrame({scene, ms: 0, duration: 1000, width: 720, height: 1280});
    assert.equal(bare.root.children[0].children.length, 0); // nothing is drawn for it
    assert.deepEqual(composeGaps(scene), ["glb"]);
    assert.deepEqual(modelHashes(scene), ["a".repeat(64)]);
});

test("a scene with no motion is still the scene's first frame", () => {
    const scene = {
        projection: "flat",
        background: "#f6f1e7",
        objects: [
            {id: "kartu", kind: "rect", size: [2, 1], position: [0.5, -0.25, 0],
                rotation: [0, 0, 0], scale: 1, opacity: 1, color: "#cfe0c8", edges: false},
        ],
        motions: [],
    };
    const frame = draw(scene, 0, 1000);
    const view = frame.root.children[0];
    assert.ok(view instanceof Group);
    assert.deepEqual(matrices(view).slice(12, 15).map(round), [0.5, -0.25, 0]);
});

test("a drawn frame frees what it built and keeps what later frames share", () => {
    const freed = [];
    const part = (name, kept) => {
        const map = new Texture();
        const mesh = new Mesh(new BoxGeometry(), new MeshBasicMaterial({map}));
        for (const [kind, own] of Object.entries({geometry: mesh.geometry, material: mesh.material, map})) {
            own.addEventListener("dispose", () => freed.push(`${name}.${kind}`));
        }
        return kept ? Object.assign(new Group(), {userData: {kept: true}}).add(mesh) : mesh;
    };
    const image = part("image");
    image.material.map.userData.kept = true;
    discard(new Group().add(part("box"), part("person", true), part("model", true).clone(true), image));
    assert.deepEqual(freed, ["box.geometry", "box.map", "box.material", "image.geometry", "image.material"]);
});

test("a verified image is shown upright and in its own colours", () => {
    const texture = imageTexture({width: 4, height: 4});
    texture.updateMatrix();
    // The top of a plane is v = 1; the first row of a decoded image is uploaded as v = 0.
    assert.equal(texture.flipY, false);
    assert.deepEqual(new Vector2(0.25, 1).applyMatrix3(texture.matrix).toArray(), [0.25, 0]);
    assert.deepEqual(new Vector2(0.25, 0).applyMatrix3(texture.matrix).toArray(), [0.25, 1]);
    assert.equal(texture.colorSpace, SRGBColorSpace);
});
