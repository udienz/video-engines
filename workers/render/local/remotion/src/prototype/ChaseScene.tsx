import React from "react";
import { useThree } from "@react-three/fiber";
import { AbsoluteFill, cancelRender, useCurrentFrame, useVideoConfig } from "remotion";
import { ThreeCanvas } from "@remotion/three";

const ramp = (t: number, start: number, end: number) => {
    const x = Math.max(0, Math.min(1, (t - start) / (end - start)));
    return x * x * (3 - 2 * x);
};

// A lateral dolly with a short push-in as Timun Mas looks back.
function TrackingCamera({ t }: { t: number }) {
    const camera = useThree((state) => state.camera);
    React.useLayoutEffect(() => {
        const push = ramp(t, 2, 3) - ramp(t, 4, 5);
        camera.position.set(t * 1.65 - 8.25, 1.8 - 0.1 * push, 6 - 0.55 * push);
        camera.updateMatrixWorld();
    }, [camera, t]);
    return null;
}
export type Action = "walk" | "run" | "look-back" | "reach" | "carry";
export type Plan = {
    environment: "forest" | "rice-fields";
    actors: Partial<Record<"timun-mas" | "buto-ijo", Action[]>>;
};
type Pose = { action: Action; progress: number; phase: number };

function RiceFields() {
    return (
        <>
            {[-14, -3, 9, 18].map((x, i) => (
                <mesh key={x} position={[x, 1, -13 - i % 2 * 3]}>
                    <coneGeometry args={[9, 7 + i % 2 * 3, 12]} />
                    <meshStandardMaterial color="#52808b" />
                </mesh>
            ))}
            {[0, 1, 2, 3].map((row) => (
                <mesh key={row} position={[0, 0.14 + row * 0.2, -3.8 - row * 2]}>
                    <boxGeometry args={[50, 0.28 + row * 0.4, 1.88]} />
                    <meshStandardMaterial color={row % 2 ? "#bad347" : "#83b452"} />
                </mesh>
            ))}
            {[-10, -4, 3, 10].map((x) => (
                <group key={x} position={[x, 0.6, -5]}>
                    <mesh position={[0, 0.85, 0]}>
                        <boxGeometry args={[2.7, 1.7, 2]} />
                        <meshStandardMaterial color="#ffc181" />
                    </mesh>
                    <mesh position={[0, 2.25, 0]} rotation={[0, Math.PI / 4, 0]}>
                        <coneGeometry args={[2.65, 1.55, 4]} />
                        <meshStandardMaterial color="#ba533b" />
                    </mesh>
                    {[-0.83, 0.97].map((side) => (
                        <group key={side} position={[side, 1.01, 1.02]}>
                            <mesh>
                                <boxGeometry args={[0.48, 0.55, 0.04]} />
                                <meshStandardMaterial color="#583b39" />
                            </mesh>
                            <mesh position={[0, 0, 0.03]}>
                                <boxGeometry args={[0.035, 0.55, 0.04]} />
                                <meshStandardMaterial color="#f5a24e" />
                            </mesh>
                        </group>
                    ))}
                    <mesh position={[0.2, 0.62, 1.01]}>
                        <boxGeometry args={[0.65, 1.24, 0.06]} />
                        <meshStandardMaterial color="#693a34" />
                    </mesh>
                </group>
            ))}
        </>
    );
}

function Landscape({ t, pixelRatio, fields }: { t: number; pixelRatio: number; fields: boolean }) {
    return (
        <ThreeCanvas
            width={360}
            height={640}
            dpr={pixelRatio}
            camera={{ position: [0, 1.8, 6], fov: 51 }}
            gl={{ antialias: true }}
            onCreated={({ gl }) => {
                const { drawingBufferWidth, drawingBufferHeight } = gl.getContext();
                if (
                    Math.abs(drawingBufferWidth - 360 * pixelRatio) > 1 ||
                    Math.abs(drawingBufferHeight - 640 * pixelRatio) > 1
                ) {
                    cancelRender(new Error(`Unexpected forest buffer: ${drawingBufferWidth}x${drawingBufferHeight}`));
                }
            }}
        >
            <TrackingCamera t={t} />
            <color attach="background" args={[fields ? "#9de0ed" : "#ffedab"]} />
            <fog attach="fog" args={["#ffe7a4", 5, fields ? 32 : 22]} />
            <hemisphereLight args={["#fff7be", "#687c64", 1.7]} />
            <directionalLight position={[5, 8, 2]} intensity={2} />
            <mesh rotation={[-Math.PI / 2, 0, 0]}>
                <planeGeometry args={[60, 60]} />
                <meshStandardMaterial color="#96aa53" />
            </mesh>
            <mesh position={[0, 0.01, 0.2]} rotation={[-Math.PI / 2, 0, 0]}>
                <planeGeometry args={[60, 5.6]} />
                <meshStandardMaterial color="#eeae5c" />
            </mesh>
            {fields ? <RiceFields /> : [0, 1, 2].map((row) => (
                <group key={row} position={[0, 0, -3 - row * 4]}>
                    {Array.from({ length: 17 }, (_, i) => {
                        const x = i * 2 + row * 0.7 - 16;
                        const h = 4.5 + Math.sin(i * 31 + row);
                        return (
                            <group
                                key={i}
                                position={[x, 0, Math.sin(i) * 0.55]}
                                rotation={[0, 0, 0.13 * Math.sin(i * 12)]}
                            >
                                <mesh position={[0, h / 2, 0]}>
                                    <cylinderGeometry args={[0.09, 0.28, h, 7]} />
                                    <meshStandardMaterial color="#513b44" />
                                </mesh>
                                {[0, 1, 2].map((k) => (
                                    <mesh
                                        key={k}
                                        position={[(k - 1) * 0.76, k === 0 ? 0.1 : h + k * 0.35, 0]}
                                        scale={[1.5, k === 0 ? 0.58 : 1.25, 1]}
                                    >
                                        <dodecahedronGeometry args={[1, 0]} />
                                        <meshStandardMaterial color={["#458554", "#176354", "#71a640"][k]} />
                                    </mesh>
                                ))}
                            </group>
                        );
                    })}
                </group>
            ))}
        </ThreeCanvas>
    );
}

function Runner({ t, giant, pose }: { t: number; giant: boolean; pose?: Pose }) {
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
    const ink = "#321e32",
        skin = giant ? "#83bc49" : "#e4985b";
    const cloth = giant ? "#993c39" : "#ffbe24";
    const handX = 22 + stride * 24 * (1 - reach) * (1 - hold) - 39 * reach + 35 * hold;
    const handY = -69 - 17 * Math.abs(stride) * (1 - reach) - 14 * hold;
    const limb = (path: string, color: string, width: number) => (
        <g fill="none" strokeLinecap="round" strokeLinejoin="round">
            <path d={path} stroke={ink} strokeWidth={width + 5} />
            <path d={path} stroke={color} strokeWidth={width} />
        </g>
    );
    return (
        <g transform={`translate(${x} ${y}) scale(${scale})`} stroke={ink} strokeWidth="3" strokeLinejoin="round">
            <ellipse cy="2" rx="55" ry="8" fill="#5c341e" opacity=".28" stroke="none" />
            <g transform={`translate(0 ${-8 * Math.abs(stride)})`}>
                {[-1, 1].map((side) => {
                    const swing = stride * side;
                    const foot = swing * 42 - 5;
                    const lift = -7 - (walking ? 10 : 24) * Math.max(0, Math.cos(phase) * side);
                    return (
                        <g key={side}>
                            {limb(
                                `M-4 -62 L${9 + swing * 22} ${-33 - 9 * swing} L${foot} ${lift}`,
                                side === 1 ? skin : "#996343",
                                15,
                            )}
                            <ellipse cx={foot + 5} cy={lift} rx="13" ry="6" fill="#45273a" />
                        </g>
                    );
                })}
                {limb(`M7 -110 L${12 - stride * 34} -83 l22 -14`, skin, 14)}
                {!giant && (
                    <path d={`M-7 -149 Q-52 -176 -103 ${-128 + stride * 11} Q-62 -114 -25 -106Z`} fill={ink} />
                )}
                <path
                    d={
                        giant
                            ? "M-44 -119 Q0 -148 52 -114 L31 -50 H-38Z"
                            : "M-21 -117 Q10 -129 28 -109 L21 -81 L37 -53 Q-6 -43 -42 -58 L-21 -89Z"
                    }
                    fill={giant ? skin : cloth}
                />
                <path d="M-31 -74 L26 -68 L32 -52 Q-4 -44 -38 -57Z" fill={giant ? cloth : "#ad4430"} />
                <path d="M-29 -69 l8 10 8 -8 8 10 8 -8 8 10 9 -8" stroke="#ffdc77" fill="none" />
                {!giant && <rect x="-31" y="-81" width="25" height="31" rx="8" fill="#72422e" />}
                <g transform={`translate(9 -152) scale(${look > 0.5 ? -1 : 1} 1)`}>
                    <ellipse rx={giant ? 51 : 43} ry="46" fill={ink} />
                    {giant && (
                        <path
                            d="M-39 -17 Q-68 -22 -60 -55 L-28 -32 M30 -33 L56 -55 Q62 -22 42 -16"
                            fill="#ffeac1"
                        />
                    )}
                    <ellipse cx="7" cy="5" rx={giant ? 45 : 36} ry="39" fill={skin} />
                    <circle cx="-27" cy="8" r="10" fill={skin} />
                    {!giant && (
                        <>
                            <path d="M-32 11 Q-14 -2 -6 -25 Q13 -8 42 -12 Q28 -55 -20 -38Z" fill={ink} />
                            <circle cx="-31" cy="-24" r="11" fill="#fff4bb" />
                            <circle cx="-31" cy="-24" r="5" fill="#f69016" />
                        </>
                    )}
                    {[4, 29].map((cx) => (
                        <g key={cx}>
                            <g transform={`scale(1 ${blink ? 0.09 : 1})`}>
                                <ellipse cx={cx} cy="2" rx="8" ry={giant ? 8 : 11 + look * 2} fill="#fffbe2" />
                                <ellipse cx={cx + 3} cy="3" rx="4" ry="6" fill={ink} />
                                <circle cx={cx + 4} cy="1" r="1.7" stroke="none" fill="white" />
                            </g>
                            <path
                                d={`M${cx - 9} ${giant ? -13 : -15} l17 ${(cx === 4 ? 1 : -1) * (giant ? 7 : -5)}`}
                                strokeWidth="4"
                            />
                        </g>
                    ))}
                    {giant ? (
                        <>
                            <path d="M-15 19 Q12 9 40 19 Q16 49 -15 19" fill={ink} />
                            <path d="M-9 24 L-6 9 L3 29 M26 28 L35 10 L36 23" fill="#fff9d5" />
                        </>
                    ) : (
                        <ellipse cx="20" cy="24" rx="7" ry={4 + look * 5} fill="#802934" />
                    )}
                </g>
                {limb(`M-15 -106 Q-39 -70 ${handX} ${handY}`, skin, 15)}
                <circle cx={handX} cy={handY} r="10" fill={skin} />
                {!giant && (pose ? hold > 0 : t >= 5.8) && (
                    <g transform={`translate(${handX} ${handY - 9}) scale(${pose ? Math.min(1, 4 * hold) : ramp(t, 5.8, 6.12)})`}>
                        <path d="M-9 -24 L9 -24 L5 -16 Q27 5 0 6 Q-23 5 -6 -16Z" fill="#fcf496" />
                        <path d="M-8 -16 H8" stroke="#d43428" strokeWidth="4" />
                    </g>
                )}
            </g>
        </g>
    );
}

type Playback = {
    plan: Plan;
    cues: { start: number; frames: number }[];
};

export const Chase = ({ time, pixelRatio = 1, playback }: { time?: number; pixelRatio?: number; playback?: Playback }) => {
    const { durationInFrames, fps } = useVideoConfig();
    const frame = useCurrentFrame();
    const t = time ?? (frame * 10) / durationInFrames;
    const fields = playback?.plan.environment === "rice-fields";
    const travel = fields ? t * 0.35 : t;
    function runner(actor: keyof Plan["actors"]) {
        const giant = actor === "buto-ijo";
        if (!playback) return <Runner t={t} giant={giant} />;
        const actions = playback.plan.actors[actor];
        if (!actions) return null;
        const { cues } = playback;
        // Integrate steps over prior cues so changing pace never resets the feet.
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
        return <Runner t={t} giant={giant} pose={{ action: actions[index], progress, phase }} />;
    }
    return (
        <AbsoluteFill>
            <Landscape t={travel} pixelRatio={pixelRatio} fields={fields} />
            <svg viewBox="0 0 360 640" style={{ position: "absolute", inset: 0 }}>
                <g
                    transform={`translate(180 400) scale(${1 + 0.13 * ramp(travel, 2, 3) - 0.13 * ramp(travel, 4, 5)}) translate(-180 -400)`}
                >
                    {runner("buto-ijo")}
                    {runner("timun-mas")}
                </g>
                {Array.from({ length: 19 }, (_, i) => (
                    <ellipse
                        key={i}
                        rx="12"
                        ry="3"
                        fill="#fff3af"
                        opacity=".58"
                        cx={400 - ((travel * 328 + i * 71) % 440)}
                        cy={445 + i * 9}
                    />
                ))}
                {Array.from({ length: 14 }, (_, i) => (
                    <path
                        key={i}
                        d="M0 0 Q-43 -18 -55 -87 Q-10 -65 0 0"
                        fill={i % 2 ? "#155849" : "#0c403c"}
                        transform={`translate(${520 - ((travel * 435 + i * 52) % 728)} 670) rotate(${(i % 3) * 29})`}
                    />
                ))}
            </svg>
        </AbsoluteFill>
    );
};
