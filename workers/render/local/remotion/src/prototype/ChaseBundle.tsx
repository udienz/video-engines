import React from "react";
import {
    AbsoluteFill,
    Audio,
    Composition,
    interpolate,
    Sequence,
    Series,
    registerRoot,
    staticFile,
    useCurrentFrame,
    useVideoConfig,
} from "remotion";
import { ComposeScene } from "../three/compose/ComposeScene";
import type { Scene as ComposePlan } from "../three/compose/state";
import { Chase, type Plan } from "./ChaseScene";
import { SceneDeck, type SceneDeckPlan } from "./SceneDeck";
import { Toba, type TobaPlan } from "./Toba";
import { Caption } from "../Caption";
import { captionWordsAt } from "../../../shared/frame-state.js";

type Scene = {
    frames: number;
    audio: string;
    shots: (
        | { template: "timun-mas-chase@1" }
        | ({ template: "story-run@1" } & (Plan | TobaPlan))
        | { template: "story-run-2.5d@1"; params: Plan }
        | { template: "scene-deck@1"; params: SceneDeckPlan }
        | { template: "compose@1"; params: ComposePlan }
    )[];
    cues: { text: string; start: number; frames: number }[];
};
type Props = { scenes: Scene[]; renderScale: number; width: number; height: number };

const ChaseBundle = ({ scenes, renderScale }: Props) => (
    <Series>
        {scenes.map((scene, index) => (
            <Series.Sequence key={index} durationInFrames={scene.frames}>
                <Shot scene={scene} renderScale={renderScale} />
            </Series.Sequence>
        ))}
    </Series>
);

const Shot = ({ scene, renderScale }: { scene: Scene; renderScale: number }) => {
    const frame = useCurrentFrame();
    const { width, height, fps } = useVideoConfig();
    const plan = scene.shots[0];
    const compose = plan.template === "compose@1" ? plan.params : undefined;
    const toba = plan.template === "story-run@1" && "toba" in plan ? plan : undefined;
    const deck = plan.template === "scene-deck@1" ? plan.params : undefined;
    const playback = plan.template === "story-run-2.5d@1"
        ? { plan: plan.params, cues: scene.cues }
        : plan.template === "story-run@1" && !("toba" in plan)
          ? { plan, cues: scene.cues }
          : undefined;
    // Map the authored pose keys to run, glance, pursuit and reach sentence boundaries.
    const time = compose || deck || playback || toba ? frame * 10 / scene.frames : interpolate(
        frame,
        [0, ...scene.cues.slice(1).map((c) => c.start), scene.frames],
        [0, 2.2, 4.2, 5, 10],
    );
    const cue = scene.cues.filter((c) => frame >= c.start && frame < c.start + c.frames).at(-1);
    return (
        <AbsoluteFill>
            {compose ? <ComposeScene scene={compose} width={width} height={height}
                ms={frame * 1000 / fps} duration={scene.frames * 1000 / fps}
                cues={scene.cues.map((c) => ({ start: c.start * 1000 / fps, end: (c.start + c.frames) * 1000 / fps }))} />
            : <div
                style={{
                    width: 360,
                    height: 640,
                    position: "relative",
                    transformOrigin: "top left",
                    transform: "scale(3)",
                }}
            >
                {deck ? (
                    <SceneDeck plan={deck} cues={scene.cues} frames={scene.frames} />
                ) : toba ? (
                    <Toba plan={toba} cues={scene.cues} frames={scene.frames} />
                ) : (
                    <Chase playback={playback} time={time} pixelRatio={3 * renderScale} />
                )}
            </div>}
            <Sequence from={scene.cues[0].start}>
                <Audio src={staticFile(scene.audio)} />
            </Sequence>
            {cue && (
                <div style={{ position: "absolute", top: "8%", left: "6%", right: "6%", textAlign: "center" }}>
                    <Caption words={captionWordsAt(cue.text, (frame - cue.start) / Math.max(1, cue.frames))} />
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
        defaultProps={{ scenes: [], renderScale: 1, width: 1080, height: 1920 } as Props}
        calculateMetadata={({ props }) => ({ width: props.width, height: props.height, durationInFrames: Math.max(1, props.scenes.reduce((sum, scene) => sum + scene.frames, 0)) })}
    />
));
