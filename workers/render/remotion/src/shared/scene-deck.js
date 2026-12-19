// The declarative parallax deck (`scene-deck@1`): rectangles, ellipses, lines and labels placed on a
// 360x640 canvas, moved by one tween each and watched by a camera that pans or zooms. The rules are
// the ones `workers/render/local/remotion/src/prototype/SceneDeck.tsx` draws, so the page shows the
// same deck: the same tween interpolation, the same depth parallax, the same camera travel.
//
// Nothing here touches the DOM. It returns numbers and says where each element goes; the page turns
// that into SVG attributes (`template.html`), and a test can compare the result without a browser.

/** Remotion's `interpolate` with both ends clamped, which is all the prototype uses. */
export const interpolate = (value, from, to, outFrom, outTo) => {
    if (to === from) return value < from ? outFrom : outTo;
    const k = Math.max(0, Math.min(1, (value - from) / (to - from)));
    return outFrom + (outTo - outFrom) * k;
};

const sentenceFrame = (cues, sentence) => cues[sentence]?.start ?? 0;

/** One element's own motion at `frame`: its position, opacity and scale, from its tween. */
export const elementAt = (element, cues, frame) => {
    let x = element.x;
    let y = element.y;
    let opacity = 1;
    let scale = 1;
    const tween = element.tween;
    if (tween) {
        const from = sentenceFrame(cues, tween.from_sentence);
        const to = sentenceFrame(cues, tween.to_sentence);
        const value = interpolate(frame, from, to, tween.from, tween.to);
        if (tween.property === "x") x = value;
        if (tween.property === "y") y = value;
        if (tween.property === "opacity") opacity = value;
        if (tween.property === "scale") scale = value;
    }
    return { x, y, opacity, scale };
};

/** The camera of a deck at `progress` (0..1): a pan in x, or a zoom around the middle. */
export const cameraAt = (move, progress) => {
    if (move === "pan-left") return { x: interpolate(progress, 0, 1, 12, -12), zoom: 1 };
    if (move === "pan-right") return { x: interpolate(progress, 0, 1, -12, 12), zoom: 1 };
    if (move === "zoom-in") return { x: 0, zoom: interpolate(progress, 0, 1, 1, 1.18) };
    if (move === "zoom-out") return { x: 0, zoom: interpolate(progress, 0, 1, 1.18, 1) };
    return { x: 0, zoom: 1 };
};

/**
 * One frame of a deck: the camera, and every element with the transform and opacity it is drawn at.
 * `layered` is true when any element names a depth, and then each element parallaxes on its own
 * instead of the whole deck moving together.
 */
export const deckFrame = ({ plan, cues = [], frame, frames }) => {
    const progress = frames <= 1 ? 1 : frame / (frames - 1);
    const camera = cameraAt(plan.camera?.move ?? "static", progress);
    const layered = plan.elements.some((element) => element.depth !== undefined);
    const elements = plan.elements.map((element) => {
        const state = elementAt(element, cues, frame);
        const depth = element.depth ?? 1;
        const cameraX = layered ? camera.x : 0;
        const cameraZoom = layered ? camera.zoom : 1;
        const parallaxZoom = 1 + (cameraZoom - 1) * depth;
        // The prototype's own transform, kept in its own order so the picture is identical.
        const transform =
            `translate(${cameraX * depth} 0) translate(180 320) ` +
            `scale(${parallaxZoom}) translate(-180 -320) translate(${state.x} ${state.y}) ` +
            `scale(${state.scale}) translate(${-element.x} ${-element.y})`;
        return { element, ...state, transform };
    });
    const group = layered
        ? undefined
        : `translate(${camera.x} 0) translate(180 320) scale(${camera.zoom}) translate(-180 -320)`;
    return { layered, group, elements };
};
