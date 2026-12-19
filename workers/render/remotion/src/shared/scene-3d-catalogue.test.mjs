// Holds the plain-JS port of the 3D catalogue (`scene-3d-catalogue.js`, which the HyperFrames page
// draws from) against a recording of the React/r3f components themselves: `scene-3d-catalogue-golden.mjs`
// transpiles them, mocks react and remotion, and walks the element tree they produce. Every case in
// `scene-3d-catalogue.golden.json` - each template at three progresses, every enum value, the
// integer bounds, several highlights and seeds - has to come out of the port identically.
//
// Instanced matrices and colours are compared by digest: the recorder and this test hash the same
// arrays, so 625 wave-field matrices are checked without storing them.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { createHash } from "node:crypto";
import { dirname, resolve } from "node:path";
import { test } from "node:test";
import {
    CATALOGUE_IDS,
    MANIFESTS,
    catalogueFrame,
    catalogueGaps,
    catalogueManifest,
    resolveParams,
} from "./scene-3d-catalogue.js";

const here = dirname(new URL(import.meta.url).pathname);
const golden = JSON.parse(readFileSync(resolve(here, "scene-3d-catalogue.golden.json"), "utf8"));
const digest = (value) => createHash("sha256").update(JSON.stringify(value)).digest("hex");

/** The port's tree in the shape the recording has: instanced matrices as digests. */
const recorded = (nodes) => {
    const walk = (node) => {
        if (Array.isArray(node)) return node.map(walk);
        if (!node || typeof node !== "object") return node;
        const out = {};
        for (const [key, value] of Object.entries(node)) {
            out[key] = node.type === "instanced" && (key === "matrices" || key === "colors")
                ? digest(value)
                : walk(value);
        }
        return out;
    };
    return walk(nodes);
};

/** Every difference between two trees, as `path: recorded != port` lines. */
const differences = (left, right, path = "", out = []) => {
    if (typeof left === "number" && typeof right === "number") {
        if (Math.abs(left - right) > 1e-6) out.push(`${path}: ${left} != ${right}`);
        return out;
    }
    if (Array.isArray(left) || Array.isArray(right)) {
        if (!Array.isArray(left) || !Array.isArray(right)) {
            out.push(`${path}: ${JSON.stringify(left)} != ${JSON.stringify(right)}`);
            return out;
        }
        if (left.length !== right.length) {
            out.push(`${path}: length ${left.length} != ${right.length}`);
            return out;
        }
        left.forEach((value, index) => differences(value, right[index], `${path}[${index}]`, out));
        return out;
    }
    if (left && right && typeof left === "object" && typeof right === "object") {
        for (const key of new Set([...Object.keys(left), ...Object.keys(right)])) {
            if (!(key in left)) out.push(`${path}.${key}: only in the port`);
            else if (!(key in right)) out.push(`${path}.${key}: only in the recording`);
            else differences(left[key], right[key], `${path}.${key}`, out);
        }
        return out;
    }
    if (left !== right) out.push(`${path}: ${JSON.stringify(left)} != ${JSON.stringify(right)}`);
    return out;
};

/** The parameters a recorded case label names (`key=value@progress`) on top of the defaults. */
const caseOf = (label) => {
    const [assign] = label.split("@");
    const [key, value] = assign.split("=");
    if (!value) return {};
    return { [key]: /^-?\d+(\.\d+)?$/.test(value) ? Number(value) : value };
};

test("every catalogue template draws what its component draws", () => {
    assert.deepEqual(Object.keys(golden).sort(), [...CATALOGUE_IDS].sort());
    let cases = 0;
    for (const [id, entry] of Object.entries(golden)) {
        const manifest = catalogueManifest(entry.manifest);
        assert.ok(manifest, `${entry.manifest} has no manifest`);
        for (const one of entry.cases) {
            const params = resolveParams(manifest, caseOf(one.case));
            const tree = catalogueFrame({
                template: entry.manifest,
                params,
                progress: Number(one.case.split("@")[1]),
                seed: one.seed,
                models: ["a".repeat(64), "b".repeat(64)],
            }).nodes;
            const found = differences(one.tree, recorded(tree), `${id}[${one.case}/${one.seed}]`);
            assert.deepEqual(found, [], found.join("\n"));
            cases++;
        }
    }
    assert.ok(cases > 200, `only ${cases} cases`);
});

test("the manifests the page resolves with are the catalogue's own", () => {
    const directory = resolve(here, "../../../local/remotion/src/three/templates");
    const files = readdirSync(directory, { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .map((entry) => resolve(directory, entry.name, "template.json"))
        .filter((file) => {
            try {
                readFileSync(file);
                return true;
            } catch {
                return false;
            }
        })
        .map((file) => JSON.parse(readFileSync(file, "utf8")))
        .filter((manifest) => CATALOGUE_IDS.includes(manifest.id));
    assert.deepEqual(
        files.map((manifest) => `${manifest.id}@${manifest.version}`).sort(),
        Object.keys(MANIFESTS).sort(),
    );
    for (const manifest of files) {
        assert.deepEqual(MANIFESTS[`${manifest.id}@${manifest.version}`], manifest);
    }
});

test("a catalogue shot is a named gap until the page can draw all of it", () => {
    // A template the catalogue does not know is named, not drawn as something else.
    assert.deepEqual(catalogueGaps("story-run@1"), ["story-run@1"]);
    assert.deepEqual(catalogueGaps("terrain_cross_section@2"), ["terrain_cross_section@2"]);
    // Parameters the manifest refuses keep the shot a gap instead of drawing a wrong picture.
    assert.deepEqual(catalogueGaps("dna_helix@1", { pairs: 99 }), ["dna_helix@1"]);
    assert.deepEqual(catalogueGaps("dna_helix@1", { nonexistent: 1 }), ["dna_helix@1"]);
    // A GLB is drawn only when the page carries three's loader and the bundle names the model.
    assert.deepEqual(catalogueGaps("model_showcase@1", {}), ["glb"]);
    assert.deepEqual(catalogueGaps("model_showcase@1", {}, { loadsModels: true }), ["glb"]);
    assert.deepEqual(
        catalogueGaps("model_showcase@1", {}, { loadsModels: true, models: ["a".repeat(64)] }),
        [],
    );
    assert.deepEqual(
        catalogueGaps("scale_comparison@1", {}, { loadsModels: true, models: ["a".repeat(64)] }),
        ["glb"],
        "scale_comparison needs both models",
    );
    assert.deepEqual(catalogueGaps("terrain_cross_section@1", {}), []);
});

test("the camera and the background come from the manifest, as the composition frames them", () => {
    const frame = catalogueFrame({ template: "orbit_object@1", progress: 0.5 });
    assert.equal(frame.background, "#0b1220");
    assert.equal(frame.pose.fov, 32);
    // orbit_object's manifest camera: from angle -0.5 dist 12 height 1.8, to 0.5 / 10.5 / 1.0.
    assert.ok(Math.abs(frame.pose.pos[0] - Math.sin(0) * 11.25) < 1e-9);
    assert.ok(Math.abs(frame.pose.pos[1] - 1.4) < 1e-9);
    const paper = catalogueFrame({ template: "orbit_object@1", params: { background: "paper" } });
    assert.equal(paper.background, "#f6f3ea");
    // A plan camera wins over the manifest's, the way `poseAt` reads it.
    const planned = catalogueFrame({
        template: "orbit_object@1",
        camera: { move: "static", from: { pos: [0, 0, 9], target: [0, 0, 0], fov: 40 } },
    });
    assert.deepEqual(planned.pose.pos, [0, 0, 9]);
    assert.equal(planned.pose.fov, 40);
});

test("every recorded tree builds with three's own classes", async () => {
    // No WebGL and no browser here: this is the graph, which is what a template's picture is made
    // of. A geometry or material the page cannot construct fails here, not on a render.
    const { buildCatalogue } = await import("./scene-3d-catalogue-page.js");
    let built = 0;
    for (const [id, entry] of Object.entries(golden)) {
        const manifest = catalogueManifest(entry.manifest);
        // A GLB is fetched and measured by the page's loader; the tree around it is checked here.
        if (id === "model_showcase" || id === "scale_comparison") continue;
        for (const one of entry.cases) {
            const frame = catalogueFrame({
                template: entry.manifest,
                params: resolveParams(manifest, caseOf(one.case)),
                progress: Number(one.case.split("@")[1]),
                seed: one.seed,
            });
            const group = buildCatalogue(frame.nodes);
            let objects = 0;
            group.traverse(() => objects++);
            assert.ok(objects > 1, `${id}[${one.case}]: nothing to draw`);
            built++;
        }
    }
    assert.ok(built > 200, `only ${built} trees built`);
});
