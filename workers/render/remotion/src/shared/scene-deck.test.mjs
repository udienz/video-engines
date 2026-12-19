// The deck rules the page draws (`scene-deck.js`) are the ones
// `workers/render/local/remotion/src/prototype/SceneDeck.tsx` applies: the same tween interpolation,
// the same group transform, the same depth parallax and the same camera travel. These cases are the
// numbers that file produces, so a drift in either renderer fails here instead of in a screenshot
// nobody compares.
import assert from "node:assert/strict";
import {test} from "node:test";
import {cameraAt, deckFrame, elementAt, interpolate} from "./scene-deck.js";

const rect = (over = {}) => ({
    id: "peta", type: "rect", x: 20, y: 40, width: 120, height: 80, fill: "#22d3ee", ...over,
});
const plan = (elements, move = "static") => ({background: "#0b1020", camera: {move}, elements});

test("a tween moves its property between two sentences and clamps at both ends", () => {
    const cues = [{start: 0, frames: 20}, {start: 20, frames: 20}];
    const element = rect({tween: {property: "opacity", from: 0, to: 1, from_sentence: 0, to_sentence: 1}});
    const at = (frame) => elementAt(element, cues, frame);
    assert.equal(at(0).opacity, 0);
    assert.equal(at(10).opacity, 0.5);
    assert.equal(at(20).opacity, 1);
    assert.equal(at(60).opacity, 1); // clamped, not extrapolated
    assert.equal(at(10).x, 20); // an opacity tween leaves the position alone
    // A tween with equal ends is a step, without dividing by zero.
    assert.equal(interpolate(5, 5, 5, 1, 9), 9);
});

test("a camera pans or zooms exactly as the prototype does", () => {
    assert.deepEqual(cameraAt("static", 0.5), {x: 0, zoom: 1});
    assert.deepEqual(cameraAt("pan-left", 0), {x: 12, zoom: 1});
    assert.deepEqual(cameraAt("pan-left", 1), {x: -12, zoom: 1});
    assert.deepEqual(cameraAt("pan-right", 0), {x: -12, zoom: 1});
    assert.ok(Math.abs(cameraAt("zoom-in", 0.5).zoom - 1.09) < 1e-9);
    assert.ok(Math.abs(cameraAt("zoom-out", 0.5).zoom - 1.09) < 1e-9);
});

test("an unlayered deck moves as one group, element transforms included", () => {
    const frame = deckFrame({plan: plan([rect()]), cues: [], frame: 0, frames: 10});
    assert.equal(frame.layered, false);
    assert.equal(frame.group, "translate(0 0) translate(180 320) scale(1) translate(-180 -320)");
    assert.equal(
        frame.elements[0].transform,
        "translate(0 0) translate(180 320) scale(1) translate(-180 -320) " +
            "translate(20 40) scale(1) translate(-20 -40)",
    );
});

test("a layered deck parallaxes each element by its own depth", () => {
    const elements = [
        rect({id: "belakang", depth: 0.5}),
        rect({id: "depan", depth: 2}),
    ];
    const frame = deckFrame({plan: plan(elements, "zoom-in"), cues: [], frame: 5, frames: 11});
    assert.equal(frame.layered, true);
    assert.equal(frame.group, undefined); // the svg group carries no transform at all
    // progress 0.5 -> zoom 1.09; 1 + (1.09 - 1) * depth
    // 1 + (zoom - 1) * depth, rounded: 1.045 behind, 1.18 in front.
    const zooms = frame.elements.map((e) => Number(/scale\(([\d.]+)\)/.exec(e.transform)[1]));
    assert.ok(Math.abs(zooms[0] - 1.045) < 1e-9);
    assert.ok(Math.abs(zooms[1] - 1.18) < 1e-9);
    assert.ok(frame.elements[0].transform.startsWith("translate(0 0)"));
});

test("the last frame of a one frame deck is its progress 1", () => {
    const frame = deckFrame({plan: plan([rect({depth: 1})], "pan-right"), cues: [], frame: 0, frames: 1});
    assert.ok(frame.elements[0].transform.startsWith("translate(12 0)"));
});
