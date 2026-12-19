// Records what the 3D catalogue's React/r3f components put on screen, so the plain-JS port the
// HyperFrames page draws from (`shared/scene-3d-catalogue.js`, `shared/scene-3d-catalogue-page.js`)
// can be checked against the components themselves rather than against a reading of them.
//
// It transpiles each component with `typescript`, mocks `remotion` and `react` (a hook shim whose
// refs are recorders, so an `instancedMesh` the component fills through `setMatrixAt` is recorded
// too), and walks the element tree into plain nodes. Instanced matrices and colours are stored as
// digests: a golden file with every wave-field matrix in it would be megabytes of numbers.
//
// Usage: node scene-3d-catalogue-golden.mjs > scene-3d-catalogue.golden.json
import { createRequire } from "node:module";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import ts from "typescript";

const require = createRequire(import.meta.url);
const here = dirname(new URL(import.meta.url).pathname);
const templates = resolve(here, "../../../local/remotion/src/three");
// The helpers the components share with the page are one module: read it, do not re-transpile it.
const shared = await import("./scene-3d.js");

const digest = (value) => createHash("sha256").update(JSON.stringify(value)).digest("hex");

// A ref recorder: the component fills it as if it were the real InstancedMesh.
const recorderMesh = () => {
    const mesh = { matrices: [], colors: [], instanceMatrix: {}, instanceColor: {} };
    mesh.current = mesh;
    mesh.setMatrixAt = (i, matrix) => {
        mesh.matrices[i] = Array.from(matrix.elements);
    };
    mesh.setColorAt = (i, color) => {
        mesh.colors[i] = color.toArray();
    };
    return mesh;
};

// A canvas that records the text drawn on it, so a caption sprite's label is captured as data.
const fakeCanvas = () => {
    const canvas = { width: 0, height: 0, __text: "" };
    canvas.getContext = () => ({
        fillStyle: "",
        font: "",
        textAlign: "",
        fillRect() {},
        fillText(text) {
            canvas.__text = text;
        },
    });
    return canvas;
};
globalThis.document = { createElement: (tag) => (tag === "canvas" ? fakeCanvas() : {}) };

const shimReact = {
    createElement: (type, props, ...children) => {
        const all = children.length ? (children.length === 1 ? children[0] : children) : undefined;
        return { type, props: { ...(props ?? {}), children: all ?? props?.children } };
    },
    Fragment: Symbol("react.fragment"),
    useState: (value) => [typeof value === "function" ? value() : value, () => {}],
    useMemo: (fn) => fn(),
    useCallback: (fn) => fn,
    useRef: (value) => (value === null || value === undefined ? recorderMesh() : { current: value }),
    useLayoutEffect: (fn) => fn(),
    useEffect: () => {},
};
shimReact.default = shimReact;

/** Transpile and run one TS/TSX module, resolving its imports the way the bundler would. */
const load = (path) => {
    const source = readFileSync(path, "utf8");
    // ESNext matters: downlevelled to ES5 a `for…of` compiles to a loop over `iterator.length`,
    // which never runs, and the recorded tree would lose whole branches.
    const compiled = ts.transpileModule(source, {
        compilerOptions: {
            target: ts.ScriptTarget.ESNext,
            module: ts.ModuleKind.CommonJS,
            jsx: ts.JsxEmit.React,
        },
    }).outputText;
    const exports = {};
    const mocked = (name) => {
        if (name === "react") return shimReact;
        if (name === "remotion") {
            return {
                cancelRender: (error) => {
                    throw error;
                },
                continueRender() {},
                delayRender: () => 0,
                staticFile: (p) => p,
            };
        }
        if (!name.startsWith(".")) return require(name);
        const base = resolve(dirname(path), name);
        if (base.endsWith("shared/scene-3d.js")) return shared;
        for (const candidate of [base, base + ".ts", base + ".tsx", base + ".js", base + "/index.ts", base + "/index.tsx"]) {
            try {
                readFileSync(candidate);
                return load(candidate);
            } catch {
                // next candidate
            }
        }
        throw new Error(`${path}: cannot resolve ${name}`);
    };
    new Function("require", "exports", "module", compiled)(mocked, exports, { exports });
    return exports;
};

const domain = load(resolve(templates, "templates/Domain.tsx"));
const model = load(resolve(templates, "templates/model_showcase/index.tsx"));
const params = load(resolve(templates, "common/params.ts"));
const components = {
    orbit_object: load(resolve(templates, "templates/orbit_object/index.tsx")).OrbitObject,
    exploded_assembly: load(resolve(templates, "templates/exploded_assembly/index.tsx"))
        .ExplodedAssembly,
    phyllotaxis: load(resolve(templates, "templates/phyllotaxis/index.tsx")).Phyllotaxis,
    solar_system: load(resolve(templates, "templates/solar_system/index.tsx")).SolarSystem,
    phone_mockup: load(resolve(templates, "templates/phone_mockup/index.tsx")).PhoneMockup,
    wave_field: load(resolve(templates, "templates/wave_field/index.tsx")).WaveField,
    city_blocks: load(resolve(templates, "templates/city_blocks/index.tsx")).CityBlocks,
    terrain_cross_section: domain.Terrain,
    molecular_structure: domain.Molecule,
    earth_globe: domain.Globe,
    particle_flow: domain.Flow,
    biological_cell: domain.Cell,
    dna_helix: domain.Helix,
    optics_lab: domain.Optics,
    fractal_growth: domain.Fractal,
    mechanical_system: domain.Mechanism,
    environment_diorama: domain.Landscape,
    network_graph: domain.Graph,
    scale_comparison: domain.Compare,
};

const round = (v) => (typeof v === "number" ? Number(v.toFixed(9)) : v);
const vec = (v) => (v && typeof v === "object" && "toArray" in v ? v.toArray().map(round) : Array.isArray(v) ? v.map(round) : v);

const MATERIALS = {
    meshStandardMaterial: "standard",
    meshBasicMaterial: "basic",
    spriteMaterial: "sprite",
};

const geometryOf = (node) => {
    if (node.props.geometry) {
        const parameters = node.props.geometry.parameters ?? {};
        const order = ["width", "height", "depth", "segments", "radius"];
        const name = node.props.geometry.type === "RoundedBoxGeometry"
            ? "roundedBoxGeometry"
            : node.props.geometry.type;
        const args = order.filter((key) => key in parameters).map((key) => round(parameters[key]));
        return args.length ? { geometry: name, args } : { geometry: name };
    }
    const child = (Array.isArray(node.props.children) ? node.props.children : [node.props.children])
        .flat(9)
        .find((c) => c && typeof c.type === "string" && c.type.endsWith("Geometry"));
    if (!child) return {};
    const args = (child.props.args ?? []).map(round);
    return args.length ? { geometry: child.type, args } : { geometry: child.type };
};

const materialOf = (node) => {
    const child = (Array.isArray(node.props.children) ? node.props.children : [node.props.children])
        .flat(9)
        .find((c) => c && typeof c.type === "string" && c.type in MATERIALS);
    if (!child) return {};
    const material = { kind: MATERIALS[child.type] };
    for (const [key, value] of Object.entries(child.props)) {
        if (key === "children" || key === "map" || key === "attach" || typeof value === "function") continue;
        material[key] = round(value);
    }
    return material;
};

const rest = (node) => {
    const kept = [];
    for (const child of (Array.isArray(node.props.children) ? node.props.children : [node.props.children]).flat(9)) {
        if (!child) continue;
        if (typeof child.type === "string" && (child.type.endsWith("Geometry") || child.type in MATERIALS)) continue;
        kept.push(child);
    }
    return kept;
};

const serialise = (node) => {
    if (node === null || node === undefined || typeof node === "boolean") return null;
    if (typeof node === "number") return node;
    if (typeof node === "string") return node;
    if (Array.isArray(node)) return node.map(serialise).flat(Infinity).filter((child) => child !== null);
    const { type, props } = node;
    if (type === shimReact.Fragment) return [].concat(serialise(props.children) ?? []).flat(Infinity);
    if (typeof type === "function") {
        // A GLB is loaded asynchronously by the component; its placement is what the page needs.
        if (type.name === "Model") return { type: "model", hash: props.hash, part: props.part };
        return serialise(type(props));
    }
    const name = String(type);
    if (name === "group") {
        const out = { type: "group" };
        for (const key of ["position", "rotation", "quaternion", "scale"]) {
            if (props[key] !== undefined) out[key] = vec(props[key]);
        }
        const children = serialise(rest(node));
        out.children = children === null ? [] : children;
        return out;
    }
    if (name === "mesh" || name === "sprite") {
        const out = { type: name, ...geometryOf(node), material: materialOf(node) };
        for (const key of ["position", "rotation", "quaternion", "scale"]) {
            if (props[key] !== undefined) out[key] = vec(props[key]);
        }
        if (name === "sprite") out.text = materialMapText(node);
        const children = serialise(rest(node));
        if (children && children.length) out.children = children;
        return out;
    }
    if (name === "instancedMesh") {
        const count = props.args?.[props.args.length - 1] ?? 0;
        const mesh = typeof props.ref === "function" ? recorderMesh() : props.ref.current;
        if (typeof props.ref === "function") props.ref(mesh);
        const out = { type: "instanced", ...geometryOf(node), material: materialOf(node), count };
        if (mesh.matrices.some(Boolean)) out.matrices = digest(mesh.matrices);
        if (mesh.colors.some(Boolean)) out.colors = digest(mesh.colors);
        return out;
    }
    if (name === "pointLight") {
        return {
            type: "light",
            light: {
                kind: "point",
                color: props.color,
                intensity: round(props.intensity),
                distance: round(props.distance),
                decay: round(props.decay),
            },
        };
    }
    throw new Error(`unrecorded element: ${name}`);
};

const materialMapText = (node) => {
    const child = (Array.isArray(node.props.children) ? node.props.children : [node.props.children])
        .flat(9)
        .find((c) => c && c.type === "spriteMaterial");
    return child?.props?.map?.image?.__text;
};

// `progress` is `into / (frames - 1)`, clamped, as `index.tsx` computes it for every template shot.
const casesOf = (manifest) => {
    const cases = [
        { label: "default@0", progress: 0 },
        { label: "default@0.55", progress: 0.55 },
        { label: "default@1", progress: 1 },
    ];
    for (const [key, spec] of Object.entries(manifest.params)) {
        if (spec.type === "string" && spec.enum.length > 1) {
            for (const value of spec.enum)
                cases.push({ label: `${key}=${value}@0.35`, progress: 0.35, params: { [key]: value } });
        } else if (spec.type === "integer" && spec.max - spec.min > 4) {
            for (const value of [spec.min, spec.max])
                cases.push({ label: `${key}=${value}@0.7`, progress: 0.7, params: { [key]: value } });
        }
        if (key === "highlight") {
            for (const value of [1, 2, 3])
                cases.push({ label: `highlight=${value}@0.45`, progress: 0.45, params: { highlight: value } });
        }
    }
    return cases;
};

const MODELS = ["a".repeat(64), "b".repeat(64)];

const record = {};
for (const file of [
    "model_showcase",
    "scale_comparison",
    "network_graph",
    "environment_diorama",
    "mechanical_system",
    "fractal_growth",
    "optics_lab",
    "dna_helix",
    "biological_cell",
    "particle_flow",
    "earth_globe",
    "molecular_structure",
    "terrain_cross_section",
    "city_blocks",
    "wave_field",
    "phone_mockup",
    "orbit_object",
    "exploded_assembly",
    "phyllotaxis",
    "solar_system",
]) {
    const manifest = JSON.parse(readFileSync(resolve(templates, "templates", file, "template.json"), "utf8"));
    const component = components[file];
    const seeds = file === "city_blocks" || file === "exploded_assembly" ? [0, 7] : [0];
    const entries = [];
    for (const one of casesOf(manifest)) {
        const resolved = params.resolveParams(manifest, one.params ?? {});
        for (const seed of seeds) {
            let element;
            if (file === "model_showcase") {
                // The wrapper group `ThreeShot.tsx` puts around the model, quoted from it.
                element = shimReact.createElement(
                    "group",
                    {
                        position: [resolved.x, resolved.y, 0],
                        scale: resolved.scale,
                        rotation: [0, one.progress * Math.PI * 2 * resolved.turns, 0],
                    },
                    shimReact.createElement(model.Model, { hash: MODELS[0], part: resolved.highlight }),
                );
            } else {
                element = component({
                    params: resolved,
                    progress: one.progress,
                    seed,
                    models: MODELS,
                });
            }
            entries.push({ case: one.label, seed, tree: [].concat(serialise(element) ?? []) });
        }
    }
    record[manifest.id] = { manifest: `${manifest.id}@${manifest.version}`, cases: entries };
}

process.stdout.write(JSON.stringify(record, null, 1));
