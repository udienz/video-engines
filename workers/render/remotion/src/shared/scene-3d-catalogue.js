// The 3D catalogue: the manifest parameters of every template in `workers/render/local/remotion/src/three/
// templates/<id>/template.json`, and the picture each one draws, as plain data both renderers can read.
//
// Remotion draws these with the React/r3f components next to each manifest; the HyperFrames page has
// no React, so the same picture is built here as a tree of meshes, groups, instances and models, and
// `scene-3d-catalogue-page.js` turns that tree into three objects. The two must not diverge, so the
// tree is recorded from the components themselves (`scene-3d-catalogue-golden.mjs`) and held by the
// test across parameters, progress and seed. The manifests travel with it for the same reason: the
// page resolves a shot's parameters with the same rules (`resolveParams`) the composition uses.
import { Color, Matrix4, Object3D, Quaternion, Vector3 } from "three";
import { hash, poseAt, smooth } from "./scene-3d.js";

export const COLORS = { teal: "#2bb3a3", amber: "#e0a43a", violet: "#8a6fd1", slate: "#7d8ea3" };
export const BACKGROUNDS = { night: "#0b1220", dusk: "#1c2340", paper: "#f6f3ea" };

const tau = Math.PI * 2;
const teal = "#26c6b6",
    blue = "#3e9fe7",
    amber = "#ffbc41",
    red = "#f46556",
    pale = "#e7edf7",
    green = "#65bb72";
const indices = (n) => Array.from({ length: n }, (_, i) => i);
const circle = (a, r, y = 0) => [Math.cos(a) * r, y, Math.sin(a) * r];

const group = (transform, children) => ({ type: "group", ...transform, children });
const mesh = (geometry, args, material, transform = {}, children) => ({
    type: "mesh",
    geometry,
    ...(args === undefined ? {} : { args }),
    material,
    ...transform,
    ...(children === undefined ? {} : { children }),
});
const instanced = (geometry, args, material, count, matrices, colors) => ({
    type: "instanced",
    geometry,
    ...(args === undefined ? {} : { args }),
    material,
    count,
    matrices,
    ...(colors === undefined ? {} : { colors }),
});
const light = (kind, props) => ({ type: "light", light: { kind, ...props } });
const std = (color, extra = {}) => ({
    kind: "standard",
    ...(color === undefined ? {} : { color }),
    ...extra,
});
const basic = (color, extra = {}) => ({
    kind: "basic",
    ...(color === undefined ? {} : { color }),
    ...extra,
});

const ball = (p, r, color) => mesh("sphereGeometry", [r, 18, 12], std(color), { position: p });
const block = (p, size, color, extra = {}) =>
    mesh("boxGeometry", size, std(color, extra), { position: p });
const rod = (a, b, r, color) => {
    const d = new Vector3(...b).sub(new Vector3(...a));
    const rotation = new Quaternion().setFromUnitVectors(
        new Vector3(0, 1, 0),
        d.clone().normalize(),
    );
    return mesh("cylinderGeometry", [r, r, d.length(), 10], std(color), {
        quaternion: [rotation.x, rotation.y, rotation.z, rotation.w],
        position: new Vector3(...a).addScaledVector(d, 0.5).toArray(),
    });
};

// The 2.5D story scenes and the compose shots own their files; this one is the 3D catalogue.
export const CATALOGUE_IDS = [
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
];

/** Fill defaults and refuse unknown or out-of-range parameters, as `three/common/params.ts` does. */
export const resolveParams = (manifest, given = {}) => {
    const out = {};
    for (const key of Object.keys(given)) {
        if (!(key in manifest.params))
            throw new Error(`${manifest.id}@${manifest.version}: unknown parameter "${key}"`);
    }
    for (const [key, spec] of Object.entries(manifest.params)) {
        const v = key in given ? given[key] : spec.default;
        if (spec.type === "string") {
            if (typeof v !== "string" || !spec.enum.includes(v))
                throw new Error(
                    `${manifest.id}@${manifest.version}: "${key}" must be one of ${spec.enum.join(", ")}`,
                );
        } else if (
            typeof v !== "number" ||
            !Number.isFinite(v) ||
            v < spec.min ||
            v > spec.max ||
            (spec.type === "integer" && !Number.isInteger(v))
        ) {
            throw new Error(
                `${manifest.id}@${manifest.version}: "${key}" must be ${
                    spec.type === "integer" ? "an integer" : "a number"
                } from ${spec.min} to ${spec.max}`,
            );
        }
        out[key] = v;
    }
    return out;
};

/** Template manifests by `id@version`, as the 3D catalogue's `registry.ts` holds them. */
export const MANIFESTS = {
    "model_showcase@1": {
        "id": "model_showcase",
        "version": 1,
        "title": "Inspect a registered model",
        "keywords": [
            "model_glb",
            "model_showcase"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "turns": {
                "type": "number",
                "min": 0,
                "max": 4,
                "default": 1
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "scale": {
                "type": "number",
                "min": 0.2,
                "max": 2,
                "default": 1
            },
            "x": {
                "type": "number",
                "min": -2,
                "max": 2,
                "default": 0
            },
            "y": {
                "type": "number",
                "min": -2,
                "max": 2,
                "default": 0
            },
            "highlight": {
                "type": "integer",
                "min": 0,
                "max": 256,
                "default": 0
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.5,
                "dist": 6.8,
                "height": 5.8
            },
            "to": {
                "angle": 0.5,
                "dist": 6.1,
                "height": 4.9
            },
            "ease": "smooth"
        }
    },
    "scale_comparison@1": {
        "id": "scale_comparison",
        "version": 1,
        "title": "Illustrative relative size",
        "keywords": [
            "scale comparison",
            "perbandingan ukuran"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "ratio": {
                "type": "number",
                "min": 0.1,
                "max": 2,
                "default": 1.5
            },
            "focus": {
                "type": "string",
                "enum": [
                    "both",
                    "left",
                    "right"
                ],
                "default": "both"
            },
            "labels": {
                "type": "string",
                "enum": [
                    "on",
                    "off"
                ],
                "default": "on"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 7.6,
                "height": 5.8
            },
            "to": {
                "angle": 0.27,
                "dist": 7.5,
                "height": 4.6
            },
            "ease": "smooth"
        }
    },
    "network_graph@1": {
        "id": "network_graph",
        "version": 1,
        "title": "Nodes and paths",
        "keywords": [
            "network graph",
            "graf jaringan",
            "topologi",
            "food web"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "layout": {
                "type": "string",
                "enum": [
                    "ring",
                    "star",
                    "chain"
                ],
                "default": "ring"
            },
            "nodes": {
                "type": "integer",
                "min": 3,
                "max": 18,
                "default": 9
            },
            "path": {
                "type": "integer",
                "min": 1,
                "max": 17,
                "default": 4
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "environment_diorama@1": {
        "id": "environment_diorama",
        "version": 1,
        "title": "Low-poly ecosystem",
        "keywords": [
            "forest canopy",
            "ekosistem",
            "aliran sungai",
            "pedesaan"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "trees": {
                "type": "integer",
                "min": 0,
                "max": 18,
                "default": 10
            },
            "region": {
                "type": "string",
                "enum": [
                    "village",
                    "forest"
                ],
                "default": "village"
            },
            "river": {
                "type": "string",
                "enum": [
                    "on",
                    "off"
                ],
                "default": "on"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "mechanical_system@1": {
        "id": "mechanical_system",
        "version": 1,
        "title": "Mechanical motion",
        "keywords": [
            "roda gigi",
            "gear pair",
            "katrol",
            "piston"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "mode": {
                "type": "string",
                "enum": [
                    "gears",
                    "pulley",
                    "piston"
                ],
                "default": "gears"
            },
            "turns": {
                "type": "number",
                "min": 0,
                "max": 3,
                "default": 1
            },
            "focus": {
                "type": "string",
                "enum": [
                    "driver",
                    "follower"
                ],
                "default": "driver"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "fractal_growth@1": {
        "id": "fractal_growth",
        "version": 1,
        "title": "Recursive branching",
        "keywords": [
            "fractal growth",
            "pohon fraktal",
            "rekursi"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "depth": {
                "type": "integer",
                "min": 2,
                "max": 7,
                "default": 6
            },
            "angle_deg": {
                "type": "number",
                "min": 12,
                "max": 50,
                "default": 29
            },
            "ratio": {
                "type": "number",
                "min": 0.45,
                "max": 0.76,
                "default": 0.69
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "optics_lab@1": {
        "id": "optics_lab",
        "version": 1,
        "title": "Light at an interface",
        "keywords": [
            "pembiasan",
            "refraction",
            "pemantulan cahaya",
            "lensa cembung"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "mode": {
                "type": "string",
                "enum": [
                    "refraction",
                    "reflection",
                    "lens",
                    "prism"
                ],
                "default": "refraction"
            },
            "angle_deg": {
                "type": "number",
                "min": 5,
                "max": 65,
                "default": 38
            },
            "index": {
                "type": "number",
                "min": 1,
                "max": 1.85,
                "default": 1.5
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "dna_helix@1": {
        "id": "dna_helix",
        "version": 1,
        "title": "DNA double helix",
        "keywords": [
            "dna",
            "heliks ganda",
            "double helix"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "pairs": {
                "type": "integer",
                "min": 6,
                "max": 24,
                "default": 16
            },
            "highlight": {
                "type": "integer",
                "min": 0,
                "max": 24,
                "default": 5
            },
            "mode": {
                "type": "string",
                "enum": [
                    "paired",
                    "unwind"
                ],
                "default": "paired"
            },
            "turns": {
                "type": "number",
                "min": 0,
                "max": 3,
                "default": 1
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "biological_cell@1": {
        "id": "biological_cell",
        "version": 1,
        "title": "Animal cell cutaway",
        "keywords": [
            "animal cell",
            "sel hewan",
            "mitokondria",
            "organel"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "view": {
                "type": "string",
                "enum": [
                    "cutaway",
                    "whole"
                ],
                "default": "cutaway"
            },
            "focus": {
                "type": "string",
                "enum": [
                    "nucleus",
                    "mitochondria"
                ],
                "default": "nucleus"
            },
            "count": {
                "type": "integer",
                "min": 3,
                "max": 10,
                "default": 7
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "particle_flow@1": {
        "id": "particle_flow",
        "version": 1,
        "title": "Particle trajectories",
        "keywords": [
            "diffusion",
            "difusi",
            "aliran udara",
            "aliran fluida",
            "konveksi"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "mode": {
                "type": "string",
                "enum": [
                    "airflow",
                    "diffusion",
                    "vortex",
                    "heat"
                ],
                "default": "airflow"
            },
            "speed": {
                "type": "number",
                "min": 0.1,
                "max": 3,
                "default": 1
            },
            "count": {
                "type": "integer",
                "min": 16,
                "max": 500,
                "default": 146
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "earth_globe@1": {
        "id": "earth_globe",
        "version": 1,
        "title": "Illustrative globe and graticule",
        "keywords": [
            "earth rotation",
            "rotasi bumi",
            "garis lintang",
            "arus laut"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "latitude": {
                "type": "number",
                "min": -90,
                "max": 90,
                "default": 0
            },
            "longitude": {
                "type": "number",
                "min": -180,
                "max": 180,
                "default": 0
            },
            "overlay": {
                "type": "string",
                "enum": [
                    "current",
                    "grid"
                ],
                "default": "current"
            },
            "turns": {
                "type": "number",
                "min": 0,
                "max": 3,
                "default": 1
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "molecular_structure@1": {
        "id": "molecular_structure",
        "version": 1,
        "title": "Molecules and ionic lattice",
        "keywords": [
            "molecule",
            "molekul",
            "kristal ion",
            "ikatan kimia"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "structure": {
                "type": "string",
                "enum": [
                    "water",
                    "methane",
                    "salt"
                ],
                "default": "water"
            },
            "turns": {
                "type": "number",
                "min": 0,
                "max": 3,
                "default": 1
            },
            "highlight": {
                "type": "integer",
                "min": 0,
                "max": 27,
                "default": 0
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "terrain_cross_section@1": {
        "id": "terrain_cross_section",
        "version": 1,
        "title": "Geological cutaway",
        "keywords": [
            "geological layers",
            "lapisan bumi",
            "gunung berapi",
            "air tanah",
            "fault line"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "medium",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "layers": {
                "type": "integer",
                "min": 3,
                "max": 6,
                "default": 4
            },
            "feature": {
                "type": "string",
                "enum": [
                    "volcano",
                    "groundwater",
                    "fault"
                ],
                "default": "volcano"
            },
            "highlight": {
                "type": "integer",
                "min": 0,
                "max": 6,
                "default": 0
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.27,
                "dist": 9.5,
                "height": 2.1
            },
            "to": {
                "angle": 0.27,
                "dist": 8.7,
                "height": 1.3
            },
            "ease": "smooth"
        }
    },
    "city_blocks@1": {
        "id": "city_blocks",
        "version": 1,
        "title": "Seeded city skyline",
        "keywords": [
            "perkotaan",
            "gedung",
            "skyscraper",
            "skyline"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "teal"
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            },
            "floors": {
                "type": "integer",
                "min": 3,
                "max": 12,
                "default": 8
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.5,
                "dist": 15,
                "height": 9
            },
            "to": {
                "angle": 0.5,
                "dist": 15,
                "height": 9
            },
            "ease": "smooth"
        }
    },
    "wave_field@1": {
        "id": "wave_field",
        "version": 1,
        "title": "Intersecting waves on a grid",
        "keywords": [
            "gelombang",
            "riak",
            "waves",
            "ripple"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "cycles": {
                "type": "number",
                "min": 1,
                "max": 5,
                "default": 2
            },
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "teal"
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.5,
                "dist": 15,
                "height": 9
            },
            "to": {
                "angle": 0.5,
                "dist": 15,
                "height": 9
            },
            "ease": "smooth"
        }
    },
    "phone_mockup@1": {
        "id": "phone_mockup",
        "version": 1,
        "title": "Rotating phone with a procedural display",
        "keywords": [
            "ponsel",
            "smartphone",
            "handphone"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "turns": {
                "type": "number",
                "min": 0,
                "max": 2,
                "default": 1
            },
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "teal"
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.5,
                "dist": 11,
                "height": 1
            },
            "to": {
                "angle": 0.5,
                "dist": 11,
                "height": 1
            },
            "ease": "smooth"
        }
    },
    "orbit_object@1": {
        "id": "orbit_object",
        "version": 1,
        "title": "One object turning in view, camera orbiting",
        "keywords": [
            "objek",
            "putar",
            "orbit",
            "object",
            "shape",
            "rotate"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 2000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "shape": {
                "type": "string",
                "enum": [
                    "torus_knot",
                    "icosahedron",
                    "box",
                    "sphere"
                ],
                "default": "torus_knot"
            },
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "teal"
            },
            "turns": {
                "type": "number",
                "min": 0,
                "max": 4,
                "default": 1
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.5,
                "dist": 12,
                "height": 1.8
            },
            "to": {
                "angle": 0.5,
                "dist": 10.5,
                "height": 1.0
            },
            "ease": "smooth"
        }
    },
    "exploded_assembly@1": {
        "id": "exploded_assembly",
        "version": 1,
        "title": "Parts of an assembly move apart and rejoin",
        "keywords": [
            "mekanisme",
            "komponen",
            "rakitan",
            "roda gigi",
            "mechanism",
            "component",
            "assembly",
            "gear"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 3000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "parts": {
                "type": "integer",
                "min": 2,
                "max": 12,
                "default": 6
            },
            "spread": {
                "type": "number",
                "min": 0,
                "max": 1,
                "default": 0.7
            },
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "amber"
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": 0.6,
                "dist": 17,
                "height": 3
            },
            "to": {
                "angle": -0.3,
                "dist": 15,
                "height": 2
            },
            "ease": "smooth"
        }
    },
    "phyllotaxis@1": {
        "id": "phyllotaxis",
        "version": 1,
        "title": "Leaves or seeds appear one by one around a stem, each turned by a fixed angle",
        "keywords": [
            "daun",
            "filotaksis",
            "phyllotaxis",
            "sudut",
            "spiral",
            "biji",
            "bunga matahari",
            "leaf",
            "seed",
            "sunflower",
            "angle"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 1500,
        "max_ms": 30000,
        "priority": 1,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "angle_deg": {
                "type": "number",
                "min": 0,
                "max": 360,
                "default": 137.5
            },
            "count": {
                "type": "integer",
                "min": 10,
                "max": 400,
                "default": 150
            },
            "item": {
                "type": "string",
                "enum": [
                    "leaf",
                    "seed"
                ],
                "default": "leaf"
            },
            "reveal": {
                "type": "string",
                "enum": [
                    "sequential",
                    "all"
                ],
                "default": "sequential"
            },
            "color": {
                "type": "string",
                "enum": [
                    "teal",
                    "amber",
                    "violet",
                    "slate"
                ],
                "default": "teal"
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": 0,
                "dist": 22,
                "height": 14
            },
            "to": {
                "angle": 0.4,
                "dist": 22,
                "height": 12
            },
            "ease": "smooth"
        }
    },
    "solar_system@1": {
        "id": "solar_system",
        "version": 1,
        "title": "A schematic Sun\u2013Earth orbit, delayed signal, and tangent path",
        "keywords": [
            "matahari",
            "bumi",
            "orbit",
            "cahaya",
            "gravitasi",
            "sun",
            "earth",
            "orbit",
            "light",
            "gravity"
        ],
        "kinds": [
            "animation_scientific",
            "animation_explanatory"
        ],
        "min_ms": 3000,
        "max_ms": 20000,
        "cost_class": "low",
        "concurrency": 2,
        "deterministic": true,
        "params": {
            "phase": {
                "type": "string",
                "enum": [
                    "orbit",
                    "signal",
                    "tangent"
                ],
                "default": "orbit"
            },
            "turns": {
                "type": "number",
                "min": 0.25,
                "max": 2,
                "default": 0.75
            },
            "background": {
                "type": "string",
                "enum": [
                    "night",
                    "dusk",
                    "paper"
                ],
                "default": "night"
            }
        },
        "camera": {
            "move": "orbit",
            "from": {
                "angle": -0.35,
                "dist": 15,
                "height": 7
            },
            "to": {
                "angle": 0.35,
                "dist": 13,
                "height": 5
            },
            "ease": "smooth"
        }
    }
};

/** The templates that show a GLB (a content addressed model from the bundle), and how many. */
const MODELS = { model_showcase: 1, scale_comparison: 2 };

/** The manifest of a `template` id, or undefined when the catalogue has no such shot. */
export const catalogueManifest = (template) => MANIFESTS[template];

/**
 * The gap names of one catalogue shot: empty when the page draws all of it. A template the
 * catalogue does not know, parameters the manifest refuses, or a model without a loader keep the
 * shot a named gap instead of drawing something else.
 */
export const catalogueGaps = (template, params = {}, { loadsModels = false, models = [] } = {}) => {
    const manifest = MANIFESTS[template];
    if (!manifest) return [template];
    try {
        resolveParams(manifest, params);
    } catch {
        return [template];
    }
    const needed = MODELS[catalogueManifest(template).id] ?? 0;
    if (needed && !(loadsModels && models.filter(Boolean).length >= needed)) return ["glb"];
    return [];
};

const geo = (lat, lon, r) =>
    circle(
        ((90 - lon) * Math.PI) / 180,
        r * Math.cos((lat * Math.PI) / 180),
        r * Math.sin((lat * Math.PI) / 180),
    );

// The 21 template.json files, one per template, in the order `registry.ts` lists them (compose has
// its own manifest in the compose scene, and is not part of the catalogue).
export const TEMPLATES = {
    terrain_cross_section(p, t) {
        const sides = [-1, 1].map((side) =>
            group(
                {
                    position: [side * 1.05, p.feature === "fault" ? side * 0.42 * t : 0, 0],
                },
                indices(p.layers).map((i) =>
                    block(
                        [0, 0.36 - (i * 2) / p.layers, 0],
                        [2.08, 1.95 / p.layers, 2.6],
                        i + 1 === p.highlight
                            ? amber
                            : p.feature === "groundwater" && i === 2
                              ? blue
                              : [green, "#b76946", "#e5bc85", "#655774", "#90664c", "#bfc1bf"][i],
                    ),
                ),
            ),
        );
        const volcano =
            p.feature !== "volcano"
                ? []
                : [
                      mesh(
                          "cylinderGeometry",
                          [0.28, 1.32, 1.2, 32, 1, false, Math.PI / 4, 1.5 * Math.PI],
                          std("#9f7560", { side: 2 }),
                          { position: [0, 1.12, 0] },
                      ),
                      rod([0, 0.64, 0], [0, 1.43 + 0.3 * t, 0], 0.18, red),
                      ball([0, 0.07, 1.32], 0.38, red),
                      rod([0, 0.1, 1.32], [0, 0.64, 1.32], 0.1, red),
                      rod([0, 0.64, 1.32], [0, 0.64, 0], 0.1, red),
                  ];
        return [group({ scale: 0.78, rotation: [0, -0.18, 0] }, [...sides, ...volcano])];
    },

    molecular_structure(p, t) {
        const water = p.structure === "water",
            crystal = p.structure === "salt";
        const points = crystal
            ? indices(27).map((i) => [
                  ((i % 3) - 1) * 1.15,
                  ((Math.floor(i / 3) % 3) - 1) * 1.15,
                  (Math.floor(i / 9) - 1) * 1.15,
              ])
            : water
              ? [
                    [0, -0.45, 0],
                    ...[-1, 1].map((s) => [
                        s * 1.6 * Math.sin((52.25 * Math.PI) / 180),
                        1.6 * Math.cos((52.25 * Math.PI) / 180) - 0.45,
                        0,
                    ]),
                ]
              : [
                    [0, 0, 0],
                    [1, 1, 1],
                    [1, -1, -1],
                    [-1, 1, -1],
                    [-1, -1, 1],
                ];
        return [
            group(
                { rotation: [0.2, t * tau * p.turns, 0] },
                points.map((q, i) => {
                    const color =
                        p.highlight === i + 1
                            ? amber
                            : crystal
                              ? i % 2
                                  ? green
                                  : blue
                              : i
                                ? pale
                                : water
                                  ? red
                                  : "#64748b";
                    const parts = [ball(q, crystal ? 0.4 : i ? 0.38 : 0.67, color)];
                    if (!crystal && i > 0) parts.push(rod(points[0], q, 0.09, pale));
                    return group({}, parts);
                }),
            ),
        ];
    },

    earth_globe(p, t) {
        const nodes = [
            ball([0, 0, 0], 1.72, "#2168a9"),
            mesh(
                "sphereGeometry",
                [1.8, 32, 24],
                basic(blue, { transparent: true, opacity: 0.12, depthWrite: false }),
            ),
            ...indices(12).map((i) =>
                mesh(
                    "torusGeometry",
                    [1.73, 0.009, 5, 48],
                    basic("#82beda"),
                    { rotation: [0, (i * Math.PI) / 12, 0] },
                ),
            ),
            ...[-60, -30, 0, 30, 60].map((lat) =>
                mesh(
                    "torusGeometry",
                    [1.73 * Math.cos((lat * Math.PI) / 180), 0.012, 5, 48],
                    basic(pale),
                    { rotation: [Math.PI / 2, 0, 0], position: [0, geo(lat, 0, 1.73)[1], 0] },
                ),
            ),
            rod(geo(p.latitude, p.longitude, 1.7), geo(p.latitude, p.longitude, 2.08), 0.03, amber),
            ball(geo(p.latitude, p.longitude, 2.08), 0.1, red),
        ];
        if (p.overlay === "current") {
            for (const i of indices(14)) {
                nodes.push(
                    ball(
                        geo(12 + 7 * Math.sin(t * tau + i * 0.13), -360 * t + i * 4, 1.79),
                        0.025 + i * 0.003,
                        teal,
                    ),
                );
            }
        }
        return [group({ rotation: [0.2, -tau * t * p.turns, 0] }, nodes)];
    },

    particle_flow(p, t) {
        const matrices = [],
            colors = [];
        const dot = new Object3D();
        for (let i = 0; i < p.count; i++) {
            const a = i * 2.399963,
                u = (i * 0.41421356 + t * p.speed) % 1,
                v = Math.sin(a),
                w = Math.cos(a);
            if (p.mode === "diffusion")
                dot.position
                    .set(v, w, Math.sin(i * 19))
                    .multiplyScalar((0.1 + t * 1.45) * (0.5 + (i / p.count) * 0.5));
            else if (p.mode === "vortex")
                dot.position.set(...circle(a + tau * t * p.speed, 1.3 + 0.38 * v, Math.sin(i) * 0.9));
            else if (p.mode === "heat")
                dot.position.set(1.5 * v, 3.4 * u - 1.7, w + 0.15 * Math.sin(t * 10 + i));
            else
                dot.position.set(
                    u * 4 - 2,
                    v + 0.36 * Math.sin(6 * u + t * 4),
                    w * 0.65,
                );
            dot.updateMatrix();
            matrices.push(dot.matrix.toArray());
            colors.push(
                new Color(p.mode === "heat" ? red : teal).lerp(new Color(pale), u).toArray(),
            );
        }
        return [
            instanced("icosahedronGeometry", [0.05, 0], std(), p.count, matrices, colors),
        ];
    },

    biological_cell(p, t) {
        const nodes = [
            mesh(
                "sphereGeometry",
                [
                    1.84,
                    36,
                    20,
                    p.view === "cutaway" ? Math.PI : 0,
                    p.view === "cutaway" ? Math.PI : tau,
                ],
                std(teal, { transparent: true, opacity: 0.28, depthWrite: false, side: 2 }),
            ),
            ball([0, 0, 0], 0.72, p.focus === "nucleus" ? amber : "#756ab9"),
            ball([0.18, 0.2, 0.54], 0.21, "#443873"),
            ...indices(p.count).map((i) =>
                group(
                    {
                        position: circle((i * tau) / p.count, 1.24, Math.sin(4 * i) * 0.62),
                        rotation: [i, 0.5, i],
                        scale: [1.65, 0.72, 0.81],
                    },
                    [
                        ball([0, 0, 0], 0.22, p.focus === "mitochondria" ? amber : red),
                        ...indices(3).map((j) =>
                            rod(
                                [j * 0.12 - 0.17, -0.1, 0.2],
                                [j * 0.12 - 0.07, 0.08, 0.2],
                                0.018,
                                pale,
                            ),
                        ),
                    ],
                ),
            ),
        ];
        return [group({ rotation: [0, 0.5 * Math.sin(t * tau), 0] }, nodes)];
    },

    dna_helix(p, t) {
        const at = (i, s) => {
            const a = (i * tau) / 10.5 + s * Math.PI;
            const gap = p.mode === "unwind" ? Math.max(0, t - i / p.pairs) * 0.94 : 0;
            return [
                0.7 * Math.cos(a) + (s ? -gap : gap),
                3.8 * (i / (p.pairs - 1) - 0.5),
                0.7 * Math.sin(a),
            ];
        };
        const pairs = indices(p.pairs).map((i) => {
            const strands = [0, 1].map((s) => {
                const a = at(i, s),
                    b = at(i, 1 - s);
                const nodes = [ball(a, 0.085, i + 1 === p.highlight ? amber : s ? teal : red)];
                if (i > 0) nodes.push(rod(at(i - 1, s), a, 0.054, s ? teal : red));
                nodes.push(
                    rod(
                        a,
                        [a[0] * 0.51 + b[0] * 0.49, a[1], a[2] * 0.51 + b[2] * 0.49],
                        0.036,
                        i + 1 === p.highlight
                            ? amber
                            : [blue, green, amber, pale][(i % 2) * 2 + s],
                    ),
                );
                return group({}, nodes);
            });
            return group({}, strands);
        });
        return [group({ rotation: [0, t * tau * p.turns, 0] }, pairs)];
    },

    optics_lab(p, t) {
        const a = (p.angle_deg * Math.PI) / 180,
            b = Math.asin(Math.sin(a) / p.index);
        const ray = (x, y, key) => {
            const k = (t * 2 + key * 0.18) % 1;
            return group({}, [
                rod(x, y, 0.027, amber),
                ball(
                    [
                        x[0] + (y[0] - x[0]) * k,
                        x[1] + (y[1] - x[1]) * k,
                        x[2] + (y[2] - x[2]) * k,
                    ],
                    0.06,
                    pale,
                ),
            ]);
        };
        if (p.mode === "lens")
            return [
                mesh("sphereGeometry", [1, 24, 16], std(blue, { transparent: true, opacity: 0.5 }), {
                    scale: [0.23, 1.4, 0.4],
                }),
                ...[-1, -0.5, 0, 0.5, 1].map((y, i) =>
                    group({}, [
                        ray([-2, y, 0.45], [0, y, 0.45], i),
                        ray([0, y, 0.45], [1.6, 0, 0.45], i + 1),
                    ]),
                ),
            ];
        if (p.mode === "prism") {
            const n = p.index,
                deviation = Math.asin(n * 0.5) - Math.PI / 6;
            const h = 1.2 * Math.cos(Math.PI / 6),
                x = h / Math.sqrt(3);
            return [
                mesh(
                    "cylinderGeometry",
                    [1.2, 1.2, 0.7, 3, 1, false, Math.PI],
                    std(blue, { transparent: true, opacity: 0.55 }),
                    { rotation: [Math.PI / 2, 0, 0] },
                ),
                ray([-2, -(2 - x) * Math.tan(deviation) + 1.2 - h, 0.4], [-x, 1.2 - h, 0.4], 0),
                ray([-x, 1.2 - h, 0.4], [x, 1.2 - h, 0.4], 1),
                ray([x, 1.2 - h, 0.4], [2, -(2 - x) * Math.tan(deviation) + 1.2 - h, 0.4], 2),
            ];
        }
        return [
            block([0, -0.85, -0.3], [4, 1.7, 0.5], blue),
            rod([0, -1.8, 0], [0, 1.8, 0], 0.009, pale),
            ray([-2 * Math.sin(a), 2 * Math.cos(a), 0.1], [0, 0, 0.1], 0),
            ray(
                [0, 0, 0.1],
                p.mode === "reflection"
                    ? [2 * Math.sin(a), 2 * Math.cos(a), 0.1]
                    : [2 * Math.sin(b), -2 * Math.cos(b), 0.1],
                1,
            ),
        ];
    },

    fractal_growth(p, t) {
        const branch = (a, l, angle, d) => {
            const k = Math.min(1, Math.max(0, t * p.depth - d + 0.65));
            if (k <= 0) return null;
            const b = [
                a[0] + Math.sin(angle) * l * k,
                a[1] + Math.cos(angle) * l * k,
                0,
            ];
            const children = [
                rod(a, b, 0.08 * l, d >= p.depth - 2 ? green : amber),
            ];
            if (d + 1 < p.depth) {
                for (const s of [-1, 1]) {
                    const child = branch(
                        b,
                        l * p.ratio,
                        angle + (s * p.angle_deg * Math.PI) / 180,
                        d + 1,
                    );
                    if (child) children.push(child);
                }
            }
            return group({}, children);
        };
        const tree = branch([0, -1.55, 0], 1.2, 0, 0);
        return tree ? [tree] : [];
    },

    mechanical_system(p, t) {
        const angle = tau * t * p.turns;
        const wheel = (x, a, c, teeth) => {
            const parts = [
                mesh("torusGeometry", [0.72, 0.135, 10, 40], std(c)),
                ball([0, 0, 0], 0.16, c),
                ...indices(4).map((i) =>
                    rod(
                        [0, 0, 0],
                        [
                            0.72 * Math.cos((i * Math.PI) / 2),
                            0.72 * Math.sin((i * Math.PI) / 2),
                            0,
                        ],
                        0.065,
                        c,
                    ),
                ),
            ];
            if (teeth) {
                for (const i of indices(14)) {
                    parts.push(
                        group({ rotation: [0, 0, (i * tau) / 14] }, [
                            block([0, 0.89, 0], [0.16, 0.22, 0.22], c),
                        ]),
                    );
                }
            }
            return group({ position: [x, 0, 0], rotation: [0, 0, a] }, parts);
        };
        const left = p.focus === "driver" ? amber : teal,
            right = p.focus === "follower" ? amber : teal;
        const crank = [0.72 * Math.cos(angle), 0.72 * Math.sin(angle), 0.18];
        const y = crank[1] + Math.sqrt(1.9 ** 2 - crank[0] ** 2);
        if (p.mode === "piston")
            return [
                group({ position: [0, -0.66, 0] }, [
                    wheel(0, angle, left, false),
                    rod(crank, [0, y, 0.18], 0.085, pale),
                    block([0, y, 0], [1.18, 0.48, 0.58], right),
                ]),
            ];
        if (p.mode === "pulley")
            return [
                group({ position: [0, 0.77, 0] }, [
                    wheel(0, (0.6 * Math.sin(angle)) / 0.86, left, false),
                    ...[-1, 1].map((s) =>
                        group({}, [
                            rod(
                                [s * 0.86, 0, 0],
                                [s * 0.86, -1.5 + s * 0.6 * Math.sin(angle), 0],
                                0.032,
                                pale,
                            ),
                            block(
                                [s * 0.86, -1.55 + s * 0.6 * Math.sin(angle), 0],
                                [0.51, 0.53, 0.51],
                                s > 0 ? right : red,
                            ),
                        ]),
                    ),
                ]),
            ];
        return [wheel(-0.93, angle, left, true), wheel(0.93, -angle + Math.PI / 14, right, true)];
    },

    environment_diorama(p, t) {
        const nodes = [
            block([0, -0.5, 0], [4, 0.46, 3.4], "#78aa66"),
            ...(p.river === "on" ? [block([0, -0.26, 0], [0.54, 0.06, 3.4], blue)] : []),
            ...indices(p.trees).map((i) =>
                group(
                    {
                        position: [
                            -1.74 + (i % 3) * 0.53,
                            -0.26,
                            Math.floor(i / 3) * 0.52 - 1.32,
                        ],
                    },
                    [
                        rod([0, 0, 0], [0, 0.5, 0], 0.056, "#814d32"),
                        mesh(
                            "coneGeometry",
                            [0.29, 0.89, 6],
                            std(i % 2 ? green : "#238268"),
                            { position: [0, 0.64, 0] },
                        ),
                    ],
                ),
            ),
        ];
        if (p.region === "village") {
            for (const i of indices(3)) {
                nodes.push(
                    group({ position: [0.87 + 0.5 * (i % 2), 0, i - 1] }, [
                        block([0, 0, 0], [0.66, 0.54, 0.64], pale),
                        mesh("coneGeometry", [0.57, 0.46, 4], std(red), {
                            position: [0, 0.49, 0],
                            rotation: [0, 0.785, 0],
                        }),
                        block([0, -0.09, 0.33], [0.16, 0.35, 0.03], "#804733"),
                    ]),
                );
            }
        }
        return [group({ rotation: [0.32, -0.33 + t * 0.66, 0] }, nodes)];
    },

    network_graph(p, t) {
        const points = indices(p.nodes).map((i) => {
            if (p.layout === "star" && !i) return [0, 0, 0];
            if (p.layout === "chain")
                return [(4 * i) / (p.nodes - 1) - 2, Math.sin(i * 2) * 0.68, 0];
            const a = (tau * i) / (p.nodes - (p.layout === "star" ? 1 : 0));
            return [1.72 * Math.cos(a), 1.72 * Math.sin(a), 0];
        });
        const nodes = points.map((q, i) => {
            const start = p.layout === "star" ? 0 : i - 1;
            const active = i > 0 && i <= p.path && i <= Math.ceil(t * p.path);
            const parts = [ball(q, active ? 0.16 : 0.12, active ? amber : teal)];
            if (i > 0) parts.push(rod(points[start], q, 0.03, active ? amber : blue));
            return group({}, parts);
        });
        if (p.layout === "ring") nodes.push(rod(points[0], points[p.nodes - 1], 0.03, blue));
        return [group({ rotation: [0, 0, 0.12 * Math.sin(t * tau)] }, nodes)];
    },

    scale_comparison(p, t, seed, models) {
        const k = 0.61 / Math.max(1, p.ratio);
        const sides = [-1, 1].map((s, i) => {
            const parts = [
                group({ scale: k * (i ? p.ratio : 1), rotation: [0, t * Math.PI, 0] }, [
                    { type: "model", hash: models[i] ?? "", part: 0 },
                ]),
            ];
            if (p.labels === "on")
                parts.push({
                    type: "sprite",
                    position: [0, -1.65, 0],
                    scale: [2.08, 0.39, 1],
                    material: { kind: "sprite" },
                    text: (i ? "B " : "A ") + (i ? p.ratio : 1) + "× (illustr.)",
                });
            return group({ position: [s * 1.09, 0, 0] }, parts);
        });
        return [
            group(
                {
                    position: [
                        (p.focus === "left" ? 1 : p.focus === "right" ? -1 : 0) * t,
                        0,
                        0,
                    ],
                },
                sides,
            ),
        ];
    },

    model_showcase(p, t, seed, models) {
        return [
            group(
                {
                    position: [p.x, p.y, 0],
                    scale: p.scale,
                    rotation: [0, t * Math.PI * 2 * p.turns, 0],
                },
                [{ type: "model", hash: models[0] ?? "", part: p.highlight }],
            ),
        ];
    },

    orbit_object(p, t) {
        const spin = t * p.turns * Math.PI * 2;
        const shape =
            p.shape === "icosahedron"
                ? ["icosahedronGeometry", [1.5, 0]]
                : p.shape === "box"
                  ? ["boxGeometry", [2, 2, 2]]
                  : p.shape === "sphere"
                    ? ["sphereGeometry", [1.5, 48, 24]]
                    : ["torusKnotGeometry", [1.1, 0.38, 160, 24]];
        return [
            mesh(shape[0], shape[1], std(COLORS[p.color], { roughness: 0.45, metalness: 0.15 }), {
                rotation: [0.3, spin, 0],
            }),
        ];
    },

    exploded_assembly(p, t, seed) {
        const apart = smooth(0, 0.5, t) * (1 - smooth(0.5, 1, t));
        const n = p.parts;
        const parts = indices(n).map((i) => {
            const level = i - (n - 1) / 2;
            const side = (hash(i, 1, seed) - 0.5) * 2;
            const radius = 0.7 + 0.5 * hash(i, 2, seed);
            const height = 0.5 + 0.25 * hash(i, 3, seed);
            const gap = apart * p.spread * 1.6;
            return mesh(
                "cylinderGeometry",
                [radius, radius, height, 32],
                std(COLORS[p.color], { roughness: 0.4, metalness: 0.3 }),
                {
                    position: [
                        side * gap * 0.8,
                        level * (height + 0.05) + level * gap,
                        0,
                    ],
                },
            );
        });
        return [group({ rotation: [0, t * Math.PI * 0.5, 0] }, parts)];
    },

    phyllotaxis(p, t) {
        const n = p.count;
        const size = Math.min(0.9, (3.2 / Math.sqrt(n)) * 1.05);
        const base = new Color(COLORS[p.color]);
        const lightColor = new Color("#ffffff");
        const matrices = [],
            colors = [];
        const matrix = new Matrix4();
        const rotation = new Quaternion();
        const color = new Color();
        for (let i = 1; i <= n; i++) {
            const theta = (i * p.angle_deg * Math.PI) / 180;
            const radius = 3.2 * Math.sqrt(i / n);
            const start = 0.85 * ((i - 1) / n);
            const shown =
                p.reveal === "all" ? 1 : smooth(start, start + 0.05, t);
            rotation.setFromAxisAngle(new Vector3(0, 1, 0), -theta);
            const s = size * shown;
            const scale =
                p.item === "seed"
                    ? new Vector3(s * 0.55, s * 0.55, s * 0.55)
                    : new Vector3(s * 1.0, s * 0.12, s * 0.5);
            matrix.compose(
                new Vector3(radius * Math.cos(theta), 1.4 * (i / n), radius * Math.sin(theta)),
                rotation,
                scale,
            );
            matrices.push(matrix.toArray());
            colors.push(color.copy(base).lerp(lightColor, 0.55 * (i / n)).toArray());
        }
        return [
            group({}, [
                mesh("cylinderGeometry", [0.06, 0.06, 1.6, 12], std("#7d8ea3", { roughness: 0.6 }), {
                    position: [0, 0.7, 0],
                }),
                instanced(
                    "sphereGeometry",
                    [1, 16, 10],
                    std(undefined, { roughness: 0.5, metalness: 0.05 }),
                    n,
                    matrices,
                    colors,
                ),
            ]),
        ];
    },

    solar_system(p, t) {
        const { phase, turns } = p;
        const orbit = (progress) => {
            const angle = progress * turns * Math.PI * 2 - Math.PI / 2;
            return [5 * Math.cos(angle), 0, 5 * Math.sin(angle)];
        };
        const earthPosition = (progress) => {
            const transition = phase === "signal" ? 0.82 : phase === "tangent" ? 0.18 : 1;
            if (progress <= transition) return orbit(progress);
            const start = orbit(transition);
            const angle = transition * turns * Math.PI * 2 - Math.PI / 2;
            const speed = 5 * turns * Math.PI * 2;
            const distance = speed * (progress - transition);
            return [start[0] - Math.sin(angle) * distance, 0, start[2] + Math.cos(angle) * distance];
        };
        const [earthX, , earthZ] = earthPosition(t);
        const sunOpacity = phase === "orbit" ? 1 : 1 - smooth(0, 0.07, t);
        const signalActive = phase === "signal" && t < 0.82;
        const tangentActive = phase === "tangent" && t > 0.18;
        const earthLit = phase === "orbit" || (phase === "signal" && t < 0.82);
        const waveRadius = 5 * Math.min(1, Math.max(0, t / 0.82));

        const dots = indices(25).map((i) => {
            const [x, , z] = earthPosition((i / 24) * t);
            return mesh(
                "sphereGeometry",
                [0.035, 8, 6],
                basic("#adc8e8", { transparent: true, opacity: 0.42 }),
                { position: [x, -0.035, z] },
            );
        });

        const nodes = [
            mesh(
                "torusGeometry",
                [5, 0.018, 8, 128],
                basic("#91a8c6", { transparent: true, opacity: 0.38 }),
                { rotation: [Math.PI / 2, 0, 0] },
            ),
            group({}, dots),
            mesh("sphereGeometry", [1.05, 40, 24], basic("#ffc45e", { transparent: true, opacity: sunOpacity })),
        ];
        if (signalActive) {
            nodes.push(light("point", { color: "#ffd78b", intensity: 1.8, distance: 14, decay: 2 }));
            if (waveRadius > 0.2)
                nodes.push(
                    mesh(
                        "torusGeometry",
                        [waveRadius, 0.045, 8, 96],
                        basic("#ffe1a8", { transparent: true, opacity: 0.82 }),
                        { rotation: [Math.PI / 2, 0, 0] },
                    ),
                );
        }
        if (phase === "orbit")
            nodes.push(light("point", { color: "#ffd78b", intensity: 2.4, distance: 18, decay: 2 }));
        nodes.push(
            group({ position: [earthX, 0, earthZ], rotation: [0.18, t * Math.PI * 2, 0] }, [
                mesh(
                    "sphereGeometry",
                    [0.48, 32, 20],
                    earthLit
                        ? std("#4d8fd0", { roughness: 0.75 })
                        : basic("#17243e"),
                ),
                mesh("sphereGeometry", [1, 16, 12], std(COLORS.teal, { roughness: 0.9 }), {
                    position: [0.26, 0.16, 0.22],
                    scale: [0.34, 0.13, 0.22],
                }),
                mesh("sphereGeometry", [1, 16, 12], std(COLORS.teal, { roughness: 0.9 }), {
                    position: [-0.22, -0.05, -0.28],
                    scale: [0.2, 0.1, 0.16],
                }),
                mesh("sphereGeometry", [0.13, 16, 10], std("#c7d0d9", { roughness: 0.8 }), {
                    position: [0.85, 0.12, 0],
                }),
            ]),
        );
        if (tangentActive)
            nodes.push(
                mesh(
                    "sphereGeometry",
                    [0.72, 20, 12],
                    basic("#ffc45e", { transparent: true, opacity: 0.14 }),
                    { position: [earthX, 0, earthZ] },
                ),
            );
        if (phase === "signal" && t >= 0.82)
            nodes.push(
                mesh(
                    "sphereGeometry",
                    [0.68, 20, 12],
                    basic("#91a8c6", { transparent: true, opacity: 0.16 }),
                    { position: [earthX, 0, earthZ] },
                ),
            );
        return [group({}, nodes)];
    },

    phone_mockup(p, t) {
        const angle = t * p.turns * Math.PI * 2;
        const nodes = [
            mesh(
                "roundedBoxGeometry",
                [2.35, 4.8, 0.24, 3, 0.12],
                std(COLORS[p.color], { metalness: 0.4, roughness: 0.3 }),
            ),
            mesh("planeGeometry", [2.12, 4.53], basic("#101932"), { position: [0, 0, 0.125] }),
            mesh("ringGeometry", [0.53, 0.7, 48, 1, 0, 5.1], basic("#78ead3"), {
                position: [0, 0.62, 0.14],
                rotation: [0, 0, -t * Math.PI * 2],
            }),
            ...[1.55, 1.2, 0.95].map((width, i) =>
                mesh(
                    "planeGeometry",
                    [width, 0.1],
                    basic(i ? "#7c95b7" : "#fff1cc"),
                    { position: [width / 2 - 0.78, -0.65 - i * 0.33, 0.14] },
                ),
            ),
            ...[1.85, 1.32].map((y) =>
                mesh("cylinderGeometry", [0.22, 0.22, 0.08, 20], std("#13203b"), {
                    position: [0.7, y, -0.13],
                    rotation: [Math.PI / 2, 0, 0],
                }),
            ),
        ];
        return [group({ rotation: [-0.08, angle, -0.1] }, nodes)];
    },

    wave_field(p, t) {
        const phase = t * p.cycles * 2 * Math.PI;
        const matrices = [];
        const matrix = new Matrix4();
        for (let i = 0; i < 625; i++) {
            const x = (i % 25) - 12;
            const z = Math.floor(i / 25) - 12;
            const y = 0.48 * Math.sin(x * 0.44 - phase) + 0.32 * Math.sin(z * 0.65 + phase);
            const size = 0.075 + y * 0.045;
            matrices.push(
                matrix.makeScale(size, size, size).setPosition(x / 4, y, z / 4).toArray(),
            );
        }
        return [
            instanced("icosahedronGeometry", [1, 0], std(COLORS[p.color]), 625, matrices),
        ];
    },

    city_blocks(p, t, seed) {
        const matrix = new Matrix4();
        const base = new Color(COLORS[p.color]);
        const tint = new Color("#fff2cc");
        const color = new Color();
        const matrices = [],
            colors = [];
        for (let i = 0; i < 49; i++) {
            const x = (i % 7) - 3;
            const z = Math.floor(i / 7) - 3;
            const start = 0.04 * (x + z + 6);
            const floors = 1 + Math.floor(hash(x, z, seed) * p.floors);
            const height = 0.24 * (1 + (floors - 1) * smooth(start, start + 0.5, t));
            matrices.push(
                matrix.makeScale(0.62, height, 0.62).setPosition(x * 0.87, height / 2, z * 0.87).toArray(),
            );
            colors.push(color.copy(base).lerp(tint, (0.65 * floors) / p.floors).toArray());
        }
        return [
            group({ position: [0, -0.8, 0] }, [
                mesh("boxGeometry", [6.3, 0.2, 6.3], std("#354967"), {
                    position: [0, -0.1, 0],
                }),
                instanced("boxGeometry", undefined, std(), 49, matrices, colors),
            ]),
        ];
    },
};

/** The manifest the page resolves a template shot with, or undefined for a shot it does not draw. */
export const manifestOf = (template) => MANIFESTS[template];

/**
 * The whole picture of one catalogue shot: the background, the camera pose and the tree. The rules
 * are the composition's own (`resolveParams`, `poseAt`, `BACKGROUNDS`), so the view is framed the
 * same way in both renderers.
 */
export const catalogueFrame = ({
    template,
    params = {},
    camera,
    progress = 0,
    seed = 0,
    models = [],
}) => {
    const manifest = MANIFESTS[template];
    if (!manifest) throw new Error(`template_missing: ${template} is not in this adapter`);
    const resolved = resolveParams(manifest, params);
    const draw = TEMPLATES[manifest.id];
    if (!draw) throw new Error(`template_missing: ${manifest.id} has no drawing rule`);
    return {
        background: BACKGROUNDS[resolved.background] ?? BACKGROUNDS.night,
        pose: poseAt(camera, manifest.camera, progress),
        nodes: draw(resolved, progress, seed, models),
    };
};
