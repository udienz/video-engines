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
function Forest({ t, pixelRatio }: { t: number; pixelRatio: number }) {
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
            <color attach="background" args={["#ffedab"]} />
            <fog attach="fog" args={["#ffe7a4", 5, 22]} />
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
            {[0, 1, 2].map((row) => (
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

function Runner({ t, giant }: { t: number; giant: boolean }) {
    const phase = t * Math.PI * (giant ? 2.8 : 4);
    const stride = Math.sin(phase);
    const blink = !giant && [2.4, 4.4, 5.72, 8.36].some((at) => Math.abs(t - at) < 0.055);
    const look = giant ? 0 : ramp(t, 2.2, 2.6) - ramp(t, 4.2, 4.6);
    const reach = giant ? 0 : ramp(t, 5, 5.65) - ramp(t, 6, 6.65);
    const hold = giant ? 0 : ramp(t, 6, 6.65);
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
                    const lift = -7 - 24 * Math.max(0, Math.cos(phase) * side);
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
                {!giant && t >= 5.8 && (
                    <g transform={`translate(${handX} ${handY - 9}) scale(${ramp(t, 5.8, 6.12)})`}>
                        <path d="M-9 -24 L9 -24 L5 -16 Q27 5 0 6 Q-23 5 -6 -16Z" fill="#fcf496" />
                        <path d="M-8 -16 H8" stroke="#d43428" strokeWidth="4" />
                    </g>
                )}
            </g>
        </g>
    );
}

export const Chase = ({ time, pixelRatio = 1 }: { time?: number; pixelRatio?: number }) => {
    const { durationInFrames } = useVideoConfig();
    const frame = useCurrentFrame();
    const t = time ?? (frame * 10) / durationInFrames;
    return (
        <AbsoluteFill>
            <Forest t={t} pixelRatio={pixelRatio} />
            <svg viewBox="0 0 360 640" style={{ position: "absolute", inset: 0 }}>
                <g
                    transform={`translate(180 400) scale(${1 + 0.13 * ramp(t, 2, 3) - 0.13 * ramp(t, 4, 5)}) translate(-180 -400)`}
                >
                    <Runner t={t} giant />
                    <Runner t={t} giant={false} />
                </g>
                {Array.from({ length: 19 }, (_, i) => (
                    <ellipse
                        key={i}
                        rx="12"
                        ry="3"
                        fill="#fff3af"
                        opacity=".58"
                        cx={400 - ((t * 328 + i * 71) % 440)}
                        cy={445 + i * 9}
                    />
                ))}
                {Array.from({ length: 14 }, (_, i) => (
                    <path
                        key={i}
                        d="M0 0 Q-43 -18 -55 -87 Q-10 -65 0 0"
                        fill={i % 2 ? "#155849" : "#0c403c"}
                        transform={`translate(${520 - ((t * 435 + i * 52) % 728)} 670) rotate(${(i % 3) * 29})`}
                    />
                ))}
            </svg>
        </AbsoluteFill>
    );
};
