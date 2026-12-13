import React from "react";
import {
    AbsoluteFill,
    Audio,
    Composition,
    interpolate,
    Sequence,
    registerRoot,
    staticFile,
    useCurrentFrame,
} from "remotion";
import { Chase } from "./ChaseScene";

type Scene = {
    frames: number;
    audio: string;
    shots: { template: string }[];
    cues: { text: string; start: number; frames: number }[];
};
type Props = { scenes: Scene[]; renderScale: number };

const ChaseBundle = ({ scenes: [scene], renderScale }: Props) => {
    const frame = useCurrentFrame();
    if (scene.shots[0].template !== "timun-mas-chase@1") throw new Error("Unsupported template");
    // Map the authored pose keys to run, glance, pursuit and reach sentence boundaries.
    const time = interpolate(
        frame,
        [0, ...scene.cues.slice(1).map((c) => c.start), scene.frames],
        [0, 2.2, 4.2, 5, 10],
    );
    const cue = scene.cues.filter((c) => frame >= c.start && frame < c.start + c.frames).at(-1);
    return (
        <AbsoluteFill>
            <div
                style={{
                    width: 360,
                    height: 640,
                    position: "relative",
                    transformOrigin: "top left",
                    transform: "scale(3)",
                }}
            >
                <Chase time={time} pixelRatio={3 * renderScale} />
            </div>
            <Sequence from={scene.cues[0].start}>
                <Audio src={staticFile(scene.audio)} />
            </Sequence>
            {cue && (
                <div style={{ position: "absolute", top: 150, left: 66, right: 66, textAlign: "center" }}>
                    <span
                        style={{
                            font: "bold 54px/1.5 DejaVu Sans",
                            color: "white",
                            backgroundColor: "#172720eb",
                            boxDecorationBreak: "clone",
                            WebkitBoxDecorationBreak: "clone",
                            padding: "6px 18px",
                            borderRadius: 12,
                        }}
                    >
                        {cue.text}
                    </span>
                </div>
            )}
        </AbsoluteFill>
    );
};

registerRoot(() => (
    <Composition
        id="ChaseBundle"
        component={ChaseBundle}
        width={1080}
        height={1920}
        fps={30}
        durationInFrames={300}
        defaultProps={{ scenes: [], renderScale: 1 } as Props}
        calculateMetadata={({ props }) => ({ durationInFrames: props.scenes[0].frames })}
    />
));
