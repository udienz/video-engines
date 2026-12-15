import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";

type Cue = { start: number; frames: number };
type Tween = {
    property: "x" | "y" | "opacity" | "scale";
    from: number;
    to: number;
    from_sentence: number;
    to_sentence: number;
};
type Element = {
    id: string;
    type: "rect" | "circle" | "ellipse" | "line" | "arrow" | "label" | "layer" | "flow";
    x: number;
    y: number;
    width: number;
    height: number;
    fill?: string;
    stroke?: string;
    stroke_width?: number;
    text?: string;
    text_color?: string;
    font_size?: number;
    tween?: Tween;
    depth?: number;
};
export type SceneDeckPlan = {
    background: string;
    camera: { move: "static" | "pan-left" | "pan-right" | "zoom-in" | "zoom-out" };
    elements: Element[];
};

const sentenceFrame = (cues: Cue[], sentence: number) => cues[sentence]?.start ?? 0;

function transformFor(element: Element, cues: Cue[], frame: number) {
    const tween = element.tween;
    let x = element.x;
    let y = element.y;
    let opacity = 1;
    let scale = 1;
    if (tween) {
        const from = sentenceFrame(cues, tween.from_sentence);
        const to = sentenceFrame(cues, tween.to_sentence);
        const value = interpolate(frame, [from, to], [tween.from, tween.to], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
        });
        if (tween.property === "x") x = value;
        if (tween.property === "y") y = value;
        if (tween.property === "opacity") opacity = value;
        if (tween.property === "scale") scale = value;
    }
    return { x, y, opacity, scale };
}

function SceneElement({ element, cues, frame, cameraX, cameraZoom }: {
    element: Element;
    cues: Cue[];
    frame: number;
    cameraX: number;
    cameraZoom: number;
}) {
    const { x, y, opacity, scale } = transformFor(element, cues, frame);
    const fill = element.fill ?? "none";
    const stroke = element.stroke ?? "none";
    const strokeWidth = element.stroke_width ?? 2;
    const depth = element.depth ?? 1;
    const parallaxZoom = 1 + (cameraZoom - 1) * depth;
    const label = element.text ? (
        <text
            x={element.x + element.width / 2}
            y={element.y + element.height / 2}
            fill={element.text_color ?? "#1f2937"}
            fontFamily="DejaVu Sans, sans-serif"
            fontSize={element.font_size ?? 20}
            textAnchor="middle"
            dominantBaseline="middle"
        >
            {element.text}
        </text>
    ) : null;
    let shape: React.ReactNode;
    if (element.type === "circle") {
        shape = <circle cx={element.x + element.width / 2} cy={element.y + element.height / 2} r={element.width / 2} fill={fill} stroke={stroke} strokeWidth={strokeWidth} />;
    } else if (element.type === "ellipse") {
        shape = <ellipse cx={element.x + element.width / 2} cy={element.y + element.height / 2} rx={element.width / 2} ry={element.height / 2} fill={fill} stroke={stroke} strokeWidth={strokeWidth} />;
    } else if (element.type === "line" || element.type === "arrow" || element.type === "flow") {
        shape = <line x1={element.x} y1={element.y} x2={element.x + element.width} y2={element.y + element.height} stroke={stroke} strokeWidth={strokeWidth} markerEnd={element.type === "line" ? undefined : "url(#scene-deck-arrow)"} />;
    } else if (element.type === "label") {
        shape = <text x={element.x} y={element.y} fill={fill} fontFamily="DejaVu Sans, sans-serif" fontSize={element.font_size ?? 24} dominantBaseline="hanging">{element.text}</text>;
    } else {
        shape = <rect x={element.x} y={element.y} width={element.width} height={element.height} rx={element.type === "layer" ? 10 : 0} fill={fill} stroke={stroke} strokeWidth={strokeWidth} />;
    }
    return (
        <g
            key={element.id}
            opacity={opacity}
            transform={
                `translate(${cameraX * depth} 0) translate(180 320) ` +
                `scale(${parallaxZoom}) translate(-180 -320) translate(${x} ${y}) ` +
                `scale(${scale}) translate(${-element.x} ${-element.y})`
            }
        >
            {shape}
            {element.type !== "label" && label}
        </g>
    );
}

export function SceneDeck({
    plan,
    cues,
    frames,
}: {
    plan: SceneDeckPlan;
    cues: Cue[];
    frames: number;
}) {
    const frame = useCurrentFrame();
    const progress = frames <= 1 ? 1 : frame / (frames - 1);
    const camera = plan.camera.move;
    const x = camera === "pan-left" ? interpolate(progress, [0, 1], [12, -12])
        : camera === "pan-right" ? interpolate(progress, [0, 1], [-12, 12]) : 0;
    const zoom = camera === "zoom-in" ? interpolate(progress, [0, 1], [1, 1.18])
        : camera === "zoom-out" ? interpolate(progress, [0, 1], [1.18, 1]) : 1;
    const layered = plan.elements.some((element) => element.depth !== undefined);
    return (
        <AbsoluteFill style={{ backgroundColor: plan.background }}>
            <svg viewBox="0 0 360 640" width={360} height={640} style={{ position: "absolute", inset: 0 }}>
                <defs>
                    <marker id="scene-deck-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                        <path d="M0 0 L8 4 L0 8Z" fill="context-stroke" />
                    </marker>
                </defs>
                <g transform={layered ? undefined : `translate(${x} 0) translate(180 320) scale(${zoom}) translate(-180 -320)`}>
                    {plan.elements.map((element) => (
                        <SceneElement
                            key={element.id}
                            element={element}
                            cues={cues}
                            frame={frame}
                            cameraX={layered ? x : 0}
                            cameraZoom={layered ? zoom : 1}
                        />
                    ))}
                </g>
            </svg>
        </AbsoluteFill>
    );
}
