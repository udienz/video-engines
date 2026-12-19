import assert from "node:assert/strict";
import {test} from "node:test";
import {landscapeTree, overlaySvg, runnerPose, storyCamera, storyClock, tobaSvg} from "./scene-story.js";
import {readFileSync} from "node:fs";

const golden = JSON.parse(readFileSync(new URL("./scene-story.golden.json", import.meta.url), "utf8"));
const plan = {
    environment: "forest",
    actors: {"timun-mas": ["walk", "look-back", "reach", "carry", "walk"]},
};
const cues = [
    {start: 0, frames: 60}, {start: 60, frames: 60}, {start: 120, frames: 60},
    {start: 180, frames: 60}, {start: 240, frames: 60},
];

test("the overlay is the markup the composition draws, frame by frame", () => {
    for (const record of golden.chase) {
        const {t} = storyClock({frame: record.frame, frames: 300, fps: 30});
        const plain = `<div>${overlaySvg({plan, cues, frame: record.frame, fps: 30, t, travel: t, playback: false})}</div>`;
        assert.equal(plain, record.markup, `frame ${record.frame}`);
        const played = `<div>${overlaySvg({plan, cues, frame: record.frame, fps: 30, t, travel: t})}</div>`;
        assert.equal(played, record.played, `frame ${record.frame} with actions`);
    }
});

// The recorded tree keeps React's own nesting (a list of islands is a list inside `children`);
// what matters is the elements in order, so both sides are flattened before they are compared.
const flat = (tree) =>
    (Array.isArray(tree)
        ? tree.flatMap(flat)
        : tree?.children
            ? {...tree, children: flat(tree.children)}
            : tree);

test("the landscape is the tree the composition builds, forest and fields", () => {
    for (const record of golden.chase) {
        assert.deepEqual(flat(landscapeTree(record.time, false)), flat(record.landscape), `frame ${record.frame}`);
        assert.deepEqual(flat(landscapeTree(record.time, true)), flat(record.fields), `frame ${record.frame} fields`);
    }
});

test("the tracking camera is the dolly the composition sets", () => {
    // No pan before t=2, a push-in between 2 and 3, released between 4 and 5.
    assert.deepEqual(storyCamera(0).position, [-8.25, 1.8, 6]);
    assert.deepEqual(storyCamera(2).position, [-4.95, 1.8, 6]);
    const pushed = storyCamera(3).position;
    assert.equal(pushed[1], 1.7);
    assert.equal(pushed[2], 5.45);
    assert.deepEqual(storyCamera(5).position, [0, 1.8, 6]);
});

test("a runner's steps accumulate across sentences, so the pace can change", () => {
    const actions = ["walk", "run", "walk", "walk", "walk"];
    const first = runnerPose({actions, cues, frame: 30, fps: 30, giant: false});
    assert.equal(first.action, "walk");
    assert.equal(first.progress, 30 / 59);
    assert.equal(first.phase, Math.PI * 2);
    // The second sentence starts where the first left off, with the faster stride of a run:
    // 60 walk frames carry 4π, then 30 run frames carry another 4π.
    const second = runnerPose({actions, cues, frame: 90, fps: 30, giant: false});
    assert.equal(second.action, "run");
    assert.equal(second.phase, Math.PI * 4 + Math.PI * 4);
    assert.equal(runnerPose({actions: undefined, cues, frame: 0, fps: 30, giant: true}), null);
});

const tobaPlans = [
    {
        toba: true,
        environment: "lake",
        actors: {
            toba: ["fish", "transform", "shout", "speak", "speak"],
            samosir: ["fish", "startle", "run", "smile", "speak"],
        },
    },
    {
        toba: true,
        environment: "hill",
        actors: {
            putri: ["walk", "speak", "walk", "speak", "walk"],
            samosir: ["walk", "run", "startle", "walk", "run"],
            toba: ["walk", "shout", "climb", "walk", "climb"],
        },
    },
    {
        toba: true,
        environment: "village",
        actors: {
            toba: ["eat", "give", "speak", "point", "speak"],
            putri: ["eat", "receive", "smile", "nod", "speak"],
        },
    },
];

test("the 2.5D story is the markup the composition draws, lake, hill and village", () => {
    for (const record of golden.toba) {
        tobaPlans.forEach((plan, k) => {
            const out = tobaSvg({plan, cues, frame: record.frame, frames: 300});
            assert.equal(out, record.markup[k], `frame ${record.frame} plan ${k}`);
        });
    }
});
