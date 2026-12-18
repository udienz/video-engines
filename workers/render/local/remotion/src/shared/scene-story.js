// The story scenes (`story-run@1`, `story-run-2.5d@1`) as data: the landscape of
// `prototype/ChaseScene.tsx` as a tree of three elements, and the character overlay (its `Runner`,
// the sparkles and the trees) as SVG. `Toba` lives beside this file.
//
// The rules, the numbers and the attribute order are the components' own, so the page draws the
// same picture the Remotion composition draws. `scene-story.test.mjs` compares this module's output
// with `scene-story.golden.json`, which was recorded from the components themselves.
//
// Escape first: every string that reaches the markup is ours (colours and path data), never a
// bundle value, so `innerHTML` in the page can only ever hold what this file built.

const SVG_ATTRS = {
    stopColor: "stop-color",
    strokeWidth: "stroke-width",
    strokeLinecap: "stroke-linecap",
    strokeLinejoin: "stroke-linejoin",
    strokeLinejoin_: "stroke-linejoin",
    fontSize: "font-size",
    textAnchor: "text-anchor",
    dominantBaseline: "dominant-baseline",
};

const attrName = (name) => SVG_ATTRS[name] ?? name;
const attrValue = (value) => (typeof value === "number" ? String(value) : String(value));

/** One SVG element, with the attribute order the JSX wrote. */
export const el = (name, attrs = [], children = []) => {
    const written = attrs
        .filter(([, value]) => value !== undefined && value !== null && value !== false)
        .map(([key, value]) => ` ${attrName(key)}="${attrValue(value)}"`)
        .join("");
    const kids = [].concat(...[].concat(children).map((kid) => (Array.isArray(kid) ? [].concat(...kid) : [kid])))
        .filter((kid) => kid !== null && kid !== undefined && kid !== "");
    if (!kids.length) return `<${name}${written}></${name}>`;
    return `<${name}${written}>${kids.join("")}</${name}>`;
};

/** Remotion's `ramp`: a smooth 0..1 step between two times, clamped at both ends. */
export const ramp = (t, start, end) => {
    const x = Math.max(0, Math.min(1, (t - start) / (end - start)));
    return x * x * (3 - 2 * x);
};

const round = (value) =>
    (Array.isArray(value)
        ? value.map(round)
        : typeof value === "number" ? Number(value.toFixed(9)) : value);

/** A three element of the landscape, shaped exactly as the recorded tree (`scene-story.golden.json`). */
const node = (element, props, children = undefined, args = undefined) => {
    const kept = {};
    for (const [key, value] of Object.entries(props)) kept[key] = round(value);
    const out = {element, props: kept};
    if (args !== undefined) out.args = args;
    if (children !== undefined) out.children = children;
    return out;
};
// Only the geometry elements carry an `args` key in the recorded tree; the rest keep it in props.
const GEOMETRY = new Set([
    "coneGeometry", "boxGeometry", "planeGeometry", "cylinderGeometry", "dodecahedronGeometry",
    "sphereGeometry", "circleGeometry", "torusGeometry",
]);
const child = (name, props = {}, args = undefined) =>
    node(
        name,
        args === undefined ? props : {...props, args},
        undefined,
        args !== undefined && GEOMETRY.has(name) ? args : undefined,
    );

const islands = (fields) =>
    [0, 1, 2].map((row) =>
        node(
            "group",
            {position: [0, 0, -3 - row * 4]},
            Array.from({length: 17}, (_, i) => {
                const x = i * 2 + row * 0.7 - 16;
                const h = 4.5 + Math.sin(i * 31 + row);
                return node(
                    "group",
                    {position: [x, 0, Math.sin(i) * 0.55], rotation: [0, 0, 0.13 * Math.sin(i * 12)]},
                    [
                        node(
                            "mesh",
                            {position: [0, h / 2, 0]},
                            [
                                child("cylinderGeometry", {}, [0.09, 0.28, h, 7]),
                                child("meshStandardMaterial", {color: "#513b44"}),
                            ],
                        ),
                        ...[0, 1, 2].map((k) =>
                            node(
                                "mesh",
                                {
                                    position: [(k - 1) * 0.76, k === 0 ? 0.1 : h + k * 0.35, 0],
                                    scale: [1.5, k === 0 ? 0.58 : 1.25, 1],
                                },
                                [
                                    child("dodecahedronGeometry", {}, [1, 0]),
                                    child("meshStandardMaterial", {
                                        color: ["#458554", "#176354", "#71a640"][k],
                                    }),
                                ],
                            ),
                        ),
                    ],
                );
            }),
        ),
    );

const riceFields = () => [
    ...[-14, -3, 9, 18].map((x, i) =>
        node(
            "mesh",
            {position: [x, 1, -13 - (i % 2) * 3]},
            [
                child("coneGeometry", {}, [9, 7 + (i % 2) * 3, 12]),
                child("meshStandardMaterial", {color: "#52808b"}),
            ],
        ),
    ),
    ...[0, 1, 2, 3].map((row) =>
        node(
            "mesh",
            {position: [0, 0.14 + row * 0.2, -3.8 - row * 2]},
            [
                child("boxGeometry", {}, [50, 0.28 + row * 0.4, 1.88]),
                child("meshStandardMaterial", {color: row % 2 ? "#bad347" : "#83b452"}),
            ],
        ),
    ),
    ...[-10, -4, 3, 10].map((x) =>
        node(
            "group",
            {position: [x, 0.6, -5]},
            [
                node(
                    "mesh",
                    {position: [0, 0.85, 0]},
                    [
                        child("boxGeometry", {}, [2.7, 1.7, 2]),
                        child("meshStandardMaterial", {color: "#ffc181"}),
                    ],
                ),
                node(
                    "mesh",
                    {position: [0, 2.25, 0], rotation: [0, Math.PI / 4, 0]},
                    [
                        child("coneGeometry", {}, [2.65, 1.55, 4]),
                        child("meshStandardMaterial", {color: "#ba533b"}),
                    ],
                ),
                ...[-0.83, 0.97].map((side) =>
                    node(
                        "group",
                        {position: [side, 1.01, 1.02]},
                        [
                            node(
                                "mesh",
                                {},
                                [
                                    child("boxGeometry", {}, [0.48, 0.55, 0.04]),
                                    child("meshStandardMaterial", {color: "#583b39"}),
                                ],
                            ),
                            node(
                                "mesh",
                                {position: [0, 0, 0.03]},
                                [
                                    child("boxGeometry", {}, [0.035, 0.55, 0.04]),
                                    child("meshStandardMaterial", {color: "#f5a24e"}),
                                ],
                            ),
                        ],
                    ),
                ),
                node(
                    "mesh",
                    {position: [0.2, 0.62, 1.01]},
                    [
                        child("boxGeometry", {}, [0.65, 1.24, 0.06]),
                        child("meshStandardMaterial", {color: "#693a34"}),
                    ],
                ),
            ],
        ),
    ),
];

/**
 * The three landscape of a story scene at `travel`: background, fog, lights and every mesh, in the
 * order `Landscape` declares them. `fields` is the rice-field environment, the forest otherwise.
 */
export const landscapeTree = (travel, fields) => [
    child("color", {attach: "background"}, [fields ? "#9de0ed" : "#ffedab"]),
    child("fog", {attach: "fog"}, ["#ffe7a4", 5, fields ? 32 : 22]),
    child("hemisphereLight", {}, ["#fff7be", "#687c64", 1.7]),
    node("directionalLight", {position: [5, 8, 2], intensity: 2}),
    node(
        "mesh",
        {rotation: [-Math.PI / 2, 0, 0]},
        [
            child("planeGeometry", {}, [60, 60]),
            child("meshStandardMaterial", {color: "#96aa53"}),
        ],
    ),
    node(
        "mesh",
        {position: [0, 0.01, 0.2], rotation: [-Math.PI / 2, 0, 0]},
        [
            child("planeGeometry", {}, [60, 5.6]),
            child("meshStandardMaterial", {color: "#eeae5c"}),
        ],
    ),
    ...(fields ? riceFields() : islands()),
];

/** The tracking camera of the landscape: a lateral dolly with a short push-in. */
export const storyCamera = (t) => {
    const push = ramp(t, 2, 3) - ramp(t, 4, 5);
    return {position: [t * 1.65 - 8.25, 1.8 - 0.1 * push, 6 - 0.55 * push], fov: 51};
};

/** One character's pose for the frame the bundle is on, from the actions its sentences name. */
export const runnerPose = ({actions, cues, frame, fps, giant}) => {
    if (!actions) return null;
    let phase = 0;
    let index = 0;
    for (const [i, cue] of cues.entries()) {
        const start = i === 0 ? 0 : cue.start;
        if (frame < start) break;
        const elapsed = Math.min(frame, cues[i + 1]?.start ?? frame) - start;
        phase += (elapsed / fps) * Math.PI * (actions[i] === "walk" ? 2 : giant ? 2.8 : 4);
        index = i;
    }
    const cue = cues[index];
    const progress = Math.min(1, Math.max(0, (frame - cue.start) / (cue.frames - 1)));
    return {action: actions[index], progress, phase};
};

const limb = (path, color, width) =>
    el(
        "g",
        [["fill", "none"], ["strokeLinecap", "round"], ["strokeLinejoin", "round"]],
        [
            el("path", [["d", path], ["stroke", "#321e32"], ["strokeWidth", width + 5]]),
            el("path", [["d", path], ["stroke", color], ["strokeWidth", width]]),
        ],
    );

/** One character of the overlay: `Runner` of `ChaseScene.tsx`, path for path. */
export const runnerSvg = (t, giant, pose) => {
    const walking = pose?.action === "walk";
    const progress = pose?.progress ?? 0;
    const phase = pose?.phase ?? t * Math.PI * (giant ? 2.8 : 4);
    const stride = Math.sin(phase) * (walking ? 0.55 : 1);
    const blink = !giant && [2.4, 4.4, 5.72, 8.36].some((at) => Math.abs(t - at) < 0.055);
    let look = giant ? 0 : ramp(t, 2.2, 2.6) - ramp(t, 4.2, 4.6);
    let reach = giant ? 0 : ramp(t, 5, 5.65) - ramp(t, 6, 6.65);
    let hold = giant ? 0 : ramp(t, 6, 6.65);
    if (pose) {
        look = pose.action === "look-back" ? ramp(progress, 0, 0.2) - ramp(progress, 0.8, 1) : 0;
        hold = pose.action === "carry" ? 1 : 0;
        reach = 0;
        if (pose.action === "reach") {
            hold = ramp(progress, 0.45, 0.85);
            reach = ramp(progress, 0, 0.4) - hold;
        }
    }
    const x = giant ? 102 + 12 * Math.sin(t * 0.9) : 221 + 17 * Math.sin(t * 1.6);
    const y = giant ? 443 : 539;
    const scale = giant ? 1.24 : 1.06;
    const ink = "#321e32";
    const skin = giant ? "#83bc49" : "#e4985b";
    const cloth = giant ? "#993c39" : "#ffbe24";
    const handX = 22 + stride * 24 * (1 - reach) * (1 - hold) - 39 * reach + 35 * hold;
    const handY = -69 - 17 * Math.abs(stride) * (1 - reach) - 14 * hold;

    const legs = [-1, 1].map((side) => {
        const swing = stride * side;
        const foot = swing * 42 - 5;
        const lift = -7 - (walking ? 10 : 24) * Math.max(0, Math.cos(phase) * side);
        return el("g", [], [
            limb(
                `M-4 -62 L${9 + swing * 22} ${-33 - 9 * swing} L${foot} ${lift}`,
                side === 1 ? skin : "#996343",
                15,
            ),
            el("ellipse", [["cx", foot + 5], ["cy", lift], ["rx", 13], ["ry", 6], ["fill", "#45273a"]]),
        ]);
    });

    const eyes = [4, 29].map((cx) =>
        el("g", [], [
            el("g", [["transform", `scale(1 ${blink ? 0.09 : 1})`]], [
                el("ellipse", [
                    ["cx", cx], ["cy", 2], ["rx", 8], ["ry", giant ? 8 : 11 + look * 2], ["fill", "#fffbe2"],
                ]),
                el("ellipse", [["cx", cx + 3], ["cy", 3], ["rx", 4], ["ry", 6], ["fill", ink]]),
                el("circle", [["cx", cx + 4], ["cy", 1], ["r", 1.7], ["stroke", "none"], ["fill", "white"]]),
            ]),
            el("path", [
                ["d", `M${cx - 9} ${giant ? -13 : -15} l17 ${(cx === 4 ? 1 : -1) * (giant ? 7 : -5)}`],
                ["strokeWidth", 4],
            ]),
        ]),
    );

    const head = el("g", [["transform", `translate(9 -152) scale(${look > 0.5 ? -1 : 1} 1)`]], [
        el("ellipse", [["rx", giant ? 51 : 43], ["ry", 46], ["fill", ink]]),
        giant
            ? el("path", [
                ["d", "M-39 -17 Q-68 -22 -60 -55 L-28 -32 M30 -33 L56 -55 Q62 -22 42 -16"],
                ["fill", "#ffeac1"],
            ])
            : null,
        el("ellipse", [["cx", 7], ["cy", 5], ["rx", giant ? 45 : 36], ["ry", 39], ["fill", skin]]),
        el("circle", [["cx", -27], ["cy", 8], ["r", 10], ["fill", skin]]),
        giant ? null : [
            el("path", [["d", "M-32 11 Q-14 -2 -6 -25 Q13 -8 42 -12 Q28 -55 -20 -38Z"], ["fill", ink]]),
            el("circle", [["cx", -31], ["cy", -24], ["r", 11], ["fill", "#fff4bb"]]),
            el("circle", [["cx", -31], ["cy", -24], ["r", 5], ["fill", "#f69016"]]),
        ],
        ...eyes,
        giant
            ? [
                el("path", [["d", "M-15 19 Q12 9 40 19 Q16 49 -15 19"], ["fill", ink]]),
                el("path", [["d", "M-9 24 L-6 9 L3 29 M26 28 L35 10 L36 23"], ["fill", "#fff9d5"]]),
            ]
            : el("ellipse", [
                ["cx", 20], ["cy", 24], ["rx", 7], ["ry", 4 + look * 5], ["fill", "#802934"],
            ]),
    ]);

    const gift = !giant && (pose ? hold > 0 : t >= 5.8)
        ? el("g", [["transform", `translate(${handX} ${handY - 9}) scale(${pose ? Math.min(1, 4 * hold) : ramp(t, 5.8, 6.12)})`]], [
            el("path", [["d", "M-9 -24 L9 -24 L5 -16 Q27 5 0 6 Q-23 5 -6 -16Z"], ["fill", "#fcf496"]]),
            el("path", [["d", "M-8 -16 H8"], ["stroke", "#d43428"], ["strokeWidth", 4]]),
        ])
        : null;

    return el(
        "g",
        [
            ["transform", `translate(${x} ${y}) scale(${scale})`],
            ["stroke", ink], ["strokeWidth", 3], ["strokeLinejoin", "round"],
        ],
        [
            el("ellipse", [
                ["cy", 2], ["rx", 55], ["ry", 8], ["fill", "#5c341e"], ["opacity", ".28"], ["stroke", "none"],
            ]),
            el("g", [["transform", `translate(0 ${-8 * Math.abs(stride)})`]], [
                ...legs,
                limb(`M7 -110 L${12 - stride * 34} -83 l22 -14`, skin, 14),
                giant ? null : el("path", [
                    ["d", `M-7 -149 Q-52 -176 -103 ${-128 + stride * 11} Q-62 -114 -25 -106Z`],
                    ["fill", ink],
                ]),
                el("path", [
                    ["d", giant
                        ? "M-44 -119 Q0 -148 52 -114 L31 -50 H-38Z"
                        : "M-21 -117 Q10 -129 28 -109 L21 -81 L37 -53 Q-6 -43 -42 -58 L-21 -89Z"],
                    ["fill", giant ? skin : cloth],
                ]),
                el("path", [["d", "M-31 -74 L26 -68 L32 -52 Q-4 -44 -38 -57Z"], ["fill", giant ? cloth : "#ad4430"]]),
                el("path", [["d", "M-29 -69 l8 10 8 -8 8 10 8 -8 8 10 9 -8"], ["stroke", "#ffdc77"], ["fill", "none"]]),
                giant ? null : el("rect", [
                    ["x", -31], ["y", -81], ["width", 25], ["height", 31], ["rx", 8], ["fill", "#72422e"],
                ]),
                head,
                limb(`M-15 -106 Q-39 -70 ${handX} ${handY}`, skin, 15),
                el("circle", [["cx", handX], ["cy", handY], ["r", 10], ["fill", skin]]),
                gift,
            ]),
        ],
    );
};

/**
 * The overlay of a story scene: the characters (giant first, then Timun Mas), the sparkles that
 * drift with the travel, and the trees along the bottom. `actions` is the plan's per-actor
 * sentence actions; a scene rendered without playback has none and the runners follow `t`.
 */
export const overlaySvg = ({plan, cues, frame, fps, t, travel, playback = true}) => {
    const running = (actor) => {
        const giant = actor === "buto-ijo";
        if (!playback) return runnerSvg(t, giant);
        const actions = plan.actors[actor];
        if (!actions) return "";
        return runnerSvg(t, giant, runnerPose({actions, cues, frame, fps, giant}));
    };
    const zoom = 1 + 0.13 * ramp(travel, 2, 3) - 0.13 * ramp(travel, 4, 5);
    const sparkles = Array.from({length: 19}, (_, i) =>
        el("ellipse", [
            ["rx", 12], ["ry", 3], ["fill", "#fff3af"], ["opacity", ".58"],
            ["cx", 400 - ((travel * 328 + i * 71) % 440)], ["cy", 445 + i * 9],
        ]),
    );
    const trees = Array.from({length: 14}, (_, i) =>
        el("path", [
            ["d", "M0 0 Q-43 -18 -55 -87 Q-10 -65 0 0"],
            ["fill", i % 2 ? "#155849" : "#0c403c"],
            [
                "transform",
                `translate(${520 - ((travel * 435 + i * 52) % 728)} 670) rotate(${(i % 3) * 29})`,
            ],
        ]),
    );
    return el("svg", [["viewBox", "0 0 360 640"], ["style", "position:absolute;inset:0"]], [
        el(
            "g",
            [["transform", `translate(180 400) scale(${zoom}) translate(-180 -400)`]],
            [running("buto-ijo"), running("timun-mas")],
        ),
        ...sparkles,
        ...trees,
    ]);
};

/** Where a story scene's clock stands: `ChaseBundle` runs time 0..10 across the scene. */
export const storyClock = ({frame, frames, fps}) => ({
    t: frames > 0 ? (frame * 10) / frames : 0,
    seconds: frame / fps,
});

// The 2.5D story (`story-run-2.5d@1`, `prototype/Toba.tsx`): one flat SVG whose layers move with
// the scene's own clock, so the whole scene is markup — no three, no canvas.

const STORY_INK = "#352437";
const STORY_SKIN = "#dc905a";
const clamp01 = (x) => Math.min(1, Math.max(0, x));

/** The goldfish of the lake story, following the same sway the component gives it. */
const fishSvg = (x, y, t) =>
    el(
        "g",
        [["transform", `translate(${x} ${y}) rotate(${15 * Math.sin(t * 5)})`]],
        [
            el("path", [["fill", "#ed6a25"], ["d", "M18 0L39 -17Q34 0 39 17Z M-9 -9L9 -23L16 -6"]]),
            el("ellipse", [["rx", 26], ["ry", 15], ["fill", "#ffbc37"]]),
            el("path", [["d", "M-4 0Q3 0 12 9Q-2 12 -4 0"], ["fill", "#ea602c"]]),
            el("circle", [["cx", -15], ["cy", -3], ["r", 4], ["fill", STORY_INK]]),
        ],
    );

/**
 * One actor of a story scene: `Actor` of `Toba.tsx`, pose for pose. `u` is the progress through the
 * sentence the actor is on, `t` the scene time in seconds, and `tense` the scene's mood.
 */
export const actorSvg = ({name, action, x, y, t, u, flip, tense}) => {
    const child = name === "samosir";
    const mother = name === "putri";
    const angry = name === "toba" && tense;
    const crying = child && (action === "run" || action === "speak");
    const lean =
        action === "shout"
            ? 9 * Math.sin(Math.PI * u)
            : action === "startle"
                ? -10 * Math.sin(Math.PI * u)
                : action === "climb"
                    ? 10
                    : tense
                        ? 4
                        : 0;
    const walking = ["run", "walk", "climb"].includes(action);
    const step = walking ? Math.sin(2 * Math.PI * u * (action === "run" ? 4 : 3)) : 0;
    const talk = ["speak", "shout", "point"].includes(action) && u > 0 && u < 1;
    const arm =
        action === "point"
            ? -48 + 6 * Math.sin(10 * u)
            : action === "eat"
                ? -65 * u
                : action === "shout"
                    ? -32 + 15 * Math.cos(8 * u)
                    : action === "fish"
                        ? 8
                        : walking
                            ? 47 + step * 36
                            : action === "give" || action === "receive"
                                ? 14
                                : 60;
    const color = mother ? "#bf3847" : child ? "#ee9b30" : "#166567";
    return el(
        "g",
        [["transform", `translate(${x} ${y}) scale(${(flip ? -1 : 1) * (child ? 0.73 : 1)} ${child ? 0.73 : 1})`]],
        [
            el("ellipse", [["rx", 41], ["ry", 7], ["fill", "#182639"], ["opacity", ".22"]]),
            el(
                "g",
                [["transform", `translate(0 ${-7 * Math.abs(step) + 2 * Math.sin(3 * t) - (action === "startle" ? 22 * Math.sin(Math.PI * u) : 0)}) rotate(${lean} 0 -40)`]],
                [
                    ...[-1, 1].map((i) =>
                        el("g", [["transform", `translate(${i * 10} -42) rotate(${i * step * 34})`]], [
                            el("path", [["d", "M0 0V35"], ["stroke", "#442e44"], ["strokeWidth", 16]]),
                            el("path", [["d", "M-7 32Q18 30 15 42H-8Z"], ["fill", STORY_INK]]),
                        ]),
                    ),
                    mother
                        ? el("rect", [["x", -40], ["y", -148], ["width", 69], ["height", 103], ["rx", 30], ["fill", STORY_INK]])
                        : null,
                    el("path", [["d", "M-19 -94Q0 -106 20 -92L32 -32H-32Z"], ["fill", color]]),
                    el("path", [["d", "M-27 -47H27M-29 -40H29M-18 -91L19 -54"], ["stroke", "#ffdb91"], ["strokeWidth", 4]]),
                    el("g", [["transform", `translate(9 -83) rotate(${arm})`]], [
                        el("path", [["d", "M0 0H42"], ["stroke", STORY_SKIN], ["strokeWidth", 14], ["strokeLinecap", "round"]]),
                        el("path", [["d", "M0 0H21"], ["stroke", color], ["strokeWidth", 20], ["strokeLinecap", "round"]]),
                        action === "fish"
                            ? el("path", [
                                ["d", "M40 5L102 -108Q143 -57 155 55"],
                                ["stroke", "#583632"], ["strokeWidth", 3], ["fill", "none"],
                            ])
                            : null,
                        ((["give", "eat", "walk"].includes(action) && !(action === "give" && u > 0.7 && mother)) ||
                            (action === "receive" && u > 0.7))
                            ? el("g", [["transform", "translate(42 -4)"]], [
                                el("path", [["d", "M-22 0Q0 -32 22 0"], ["fill", "#fff3ca"]]),
                                el("path", [["d", "M-24 0H24L13 16H-13Z"], ["fill", "#86462b"]]),
                            ])
                            : null,
                    ]),
                    el(
                        "g",
                        [["transform", `translate(0 -124) rotate(${action === "nod" ? 12 * Math.sin(t * 7) : 4 * Math.sin(t * 2)})`]],
                        [
                            el("circle", [["cy", -5], ["r", 39], ["fill", STORY_INK]]),
                            mother ? el("circle", [["cx", -24], ["cy", -35], ["r", 18], ["fill", STORY_INK]]) : null,
                            el("ellipse", [["cx", 6], ["rx", 34], ["ry", 35], ["fill", STORY_SKIN]]),
                            el("path", [["d", "M-32 6Q-50 -53 11 -42Q39 -40 41 -14Q16 -9 -6 -22L-21 6Z"], ["fill", STORY_INK]]),
                            mother
                                ? null
                                : el("path", [["d", "M-37 -24L38 -30L41 -19L-36 -12L-54 -2L-44 -22Z"], ["fill", child ? "#138582" : "#c13f39"]]),
                            mother ? el("circle", [["cx", -29], ["cy", -16], ["r", 9], ["fill", "#ffd966"]]) : null,
                            ...[-3, 26].map((i) =>
                                el("ellipse", [["cx", i], ["cy", 2], ["rx", 4], ["ry", t % 3 < 0.12 ? 1 : 6], ["fill", STORY_INK]]),
                            ),
                            talk
                                ? el("ellipse", [["cx", 13], ["cy", 19], ["rx", 8], ["ry", 5 + 4 * Math.sin(t * 23)], ["fill", STORY_INK]])
                                : el("path", [
                                    ["d", tense ? "M5 21Q13 12 21 21" : "M5 16Q13 24 21 16"],
                                    ["fill", "none"], ["stroke", STORY_INK], ["strokeWidth", 3],
                                ]),
                            angry ? el("path", [["d", "M-10 -12L6 -6M20 -6L34 -12"], ["stroke", STORY_INK], ["strokeWidth", 5]]) : null,
                            tense && !angry
                                ? el("path", [
                                    ["d", "M-11 -7Q-3 -8 4 -14M19 -14Q25 -8 34 -7"],
                                    ["stroke", STORY_INK], ["strokeWidth", 4], ["fill", "none"], ["strokeLinecap", "round"],
                                ])
                                : null,
                            crying
                                ? [-4, 26].map((i) =>
                                    el("ellipse", [
                                        ["cx", i], ["cy", 10 + ((t * 38 + i + 5) % 19)],
                                        ["rx", 3], ["ry", 5], ["fill", "#b2efff"],
                                    ]),
                                )
                                : null,
                        ],
                    ),
                ],
            ),
        ],
    );
};

/**
 * A 2.5D story scene (`Toba.tsx`) as SVG: sky, sea and hill, the actors on the ground, and the
 * water and trees around them. `plan.actors` names each actor's sentence actions; the shot's own
 * sentence timings choose which one is playing.
 */
export const tobaSvg = ({plan, cues, frame, frames}) => {
    const t = frame / 30;
    const p = frame / frames;
    const idx = Math.max(0, cues.filter((c) => frame >= c.start).length - 1);
    const u = clamp01((frame - cues[idx].start) / cues[idx].frames);
    const e = plan.environment;
    const lake = e === "lake";
    const hill = e === "hill";
    const river = e.startsWith("river");
    const village = ["village", "yard", "kitchen"].includes(e);
    const water = lake ? 470 - 185 * clamp01(p * 1.8) : hill ? 660 - 130 * p : 462;
    return el("svg", [["width", "360"], ["height", "640"], ["viewBox", "0 0 360 640"]], [
        el("defs", [], [
            el("linearGradient", [["id", "sky"], ["x2", "0"], ["y2", "1"]], [
                el("stop", [["stopColor", hill ? "#293750" : "#398fac"]]),
                el("stop", [["offset", ".55"], ["stopColor", hill ? "#9cb3bb" : "#ffe4aa"]]),
            ]),
            el("linearGradient", [["id", "blue"], ["x2", "0"], ["y2", "1"]], [
                el("stop", [["stopColor", "#4ec7bd"]]),
                el("stop", [["offset", "1"], ["stopColor", "#124966"]]),
            ]),
        ]),
        el("rect", [["width", 360], ["height", 640], ["fill", "url(#sky)"]]),
        hill ? null : el("circle", [["cx", 248 - 30 * p], ["cy", 175 + 15 * p], ["r", 48], ["fill", "#fff1bb"]]),
        ...[0, 1, 2].map((i) =>
            el("path", [
                ["transform", `translate(${-25 + p * 8 * (i + 1)} ${i * 42})`],
                ["fill", ["#6d9f9a", "#367b77", "#255958"][i]],
                ["d", i === 1
                    ? "M-60 302Q83 283 207 190Q290 258 450 179V470H-60Z"
                    : "M-60 165Q100 172 190 284Q340 214 450 273V470H-60Z"],
            ]),
        ),
        el("path", [["d", "M0 349Q190 305 360 347V640H0Z"], ["fill", "#90ad53"]]),
        village
            ? el("g", [["transform", `translate(${-15 * p} 0)`]], [
                el("path", [["d", "M36 268H298V410H36Z"], ["fill", "#9b5334"]]),
                el("path", [["d", "M0 163Q151 290 340 156L290 285H47Z"], ["fill", "#542e36"]]),
                el("path", [
                    ["d", "M12 179Q152 306 328 173M43 288H300M43 300H300"],
                    ["fill", "none"], ["stroke", "#edac51"], ["strokeWidth", 7],
                ]),
                el("path", [["d", "M135 313H193V410H135Z M58 316H102V361H58Z M223 316H267V361H223Z"], ["fill", "#332537"]]),
            ])
            : null,
        el("path", [["d", "M0 412Q182 374 360 410V640H0Z"], ["fill", "#c7bd67"]]),
        el("path", [["d", "M0 572Q279 477 142 391Q352 491 179 640H0Z"], ["fill", "#eec27d"]]),
        lake || hill || river
            ? el("g", [["transform", `translate(0 ${water})`]], [
                el("rect", [["width", 360], ["height", 400], ["fill", "url(#blue)"]]),
                ...Array.from({length: 42}, (_, i) =>
                    el("path", [
                        ["d", `M${((i * 79 + t * 12) % 430) - 66} ${i * 9}h${19 + (i % 5) * 8}`],
                        ["stroke", "#a2e4d5"], ["strokeWidth", 3], ["opacity", ".65"],
                    ]),
                ),
            ])
            : null,
        hill || lake
            ? el("path", [
                ["d", lake ? "M18 400Q186 232 342 400Q145 436 18 400" : "M0 480Q224 457 360 234V525H0Z"],
                ["fill", "#547e41"], ["stroke", "#92ad4f"], ["strokeWidth", 9],
            ])
            : null,
        el("g", [["transform", `translate(180 350) scale(${1 + p * 0.05}) translate(-180 -350)`]], [
            ...Object.entries(plan.actors).flatMap(([name, list]) => {
                const action = list[idx];
                const child = name === "samosir";
                if (name === "ikan-emas")
                    return [
                        fishSvg(300 - 72 * p, idx ? 480 - 181 * Math.sin(Math.PI * u) : 504 + 10 * Math.sin(t * 4), t),
                    ];
                const x = child
                    ? lake
                        ? 180
                        : hill
                            ? idx ? 160 + 135 * u : 160
                            : e === "trail"
                                ? 67 + 110 * (idx ? 1 : u)
                                : action === "run"
                                    ? 315 - 95 * u
                                    : e === "yard" && list.includes("smile")
                                        ? 180
                                        : 220
                    : name === "putri" && ["riverbank", "village"].includes(e)
                        ? 249
                        : name === "putri" && plan.actors.toba
                            ? 276
                            : 85;
                const y = lake ? 357 : hill && child ? 433 - (idx ? 116 * u : 0) : river ? 444 : 481;
                const magic = action === "transform";
                return [
                    el("g", [], [
                        magic && u < 0.56 ? fishSvg(x, 426 - u * 180, t) : null,
                        el("g", [["opacity", magic
                            ? clamp01((u - 0.4) * 6)
                            : child && list.includes("smile")
                                ? clamp01((p - 0.32) * 8)
                                : 1]], [
                            actorSvg({
                                name, action, x, y, t, u,
                                tense: hill || lake || e === "field" || (e === "yard" && !plan.actors.toba),
                                flip: hill && child ? !idx : x > 190 && !hill && e !== "trail",
                            }),
                        ]),
                        magic
                            ? Array.from({length: 24}, (_, i) =>
                                el("circle", [
                                    ["cx", x + 69 * Math.cos(i * 7 + t * 4)],
                                    ["cy", 445 - ((u * 300 + i * 19) % 225)],
                                    ["r", 4 + 3 * Math.sin(i + t * 8)],
                                    ["fill", "#fff2a6"],
                                ]),
                            )
                            : null,
                    ]),
                ];
            }),
        ]),
        hill
            ? Array.from({length: 95}, (_, i) =>
                el("path", [
                    ["d", `M${(i * 73 - 90 * t + 1080) % 390} ${((i * 37 + t * 500) % 680) - 40}l-7 28`],
                    ["stroke", "#dcf5ff"], ["strokeWidth", 2], ["opacity", ".63"],
                ]),
            )
            : null,
        ...[0, 1].map((i) =>
            el("g", [["transform", `translate(${i * 360} 640) scale(${1 - 2 * i} 1) rotate(${3 * Math.sin(t)})`]], [
                el("path", [["d", "M0 0V-155Q46 -118 30 -47Q71 -108 125 -76L62 -25Q114 -48 155 0Z"], ["fill", "#123f42"]]),
                el("path", [["d", "M0 0Q12 -74 81 -121Q58 -50 0 0"], ["fill", "#246658"]]),
            ]),
        ),
    ]);
};
