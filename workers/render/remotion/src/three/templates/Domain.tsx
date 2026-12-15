import React from "react";
import {
    CanvasTexture,
    Color,
    InstancedMesh,
    Object3D,
    Quaternion,
    Vector3,
} from "three";
import { Model } from "./model_showcase";

type Point = [number, number, number];
type Props = {
    params: Record<string, any>;
    progress: number;
    models?: string[];
};
const tau = Math.PI * 2;
const teal = "#26c6b6",
    blue = "#3e9fe7",
    amber = "#ffbc41",
    red = "#f46556",
    pale = "#e7edf7",
    green = "#65bb72";
const indices = (n: number) => Array.from({ length: n }, (_, i) => i);
const circle = (a: number, r: number, y = 0): Point => [
    Math.cos(a) * r,
    y,
    Math.sin(a) * r,
];
const ball = (p: Point, r: number, c: string, key = 0) => (
    <mesh key={key} position={p}>
        <sphereGeometry args={[r, 18, 12]} />
        <meshStandardMaterial color={c} />
    </mesh>
);
const block = (p: Point, size: Point, c: string, key = 0) => (
    <mesh key={key} position={p}>
        <boxGeometry args={size} />
        <meshStandardMaterial color={c} />
    </mesh>
);
const rod = (a: Point, b: Point, r: number, c: string, key = 0) => {
    const d = new Vector3(...b).sub(new Vector3(...a));
    const rotation = new Quaternion().setFromUnitVectors(
        new Vector3(0, 1, 0),
        d.clone().normalize(),
    );
    return (
        <mesh
            key={key}
            quaternion={rotation}
            position={new Vector3(...a).addScaledVector(d, 0.5)}
        >
            <cylinderGeometry args={[r, r, d.length(), 10]} />
            <meshStandardMaterial color={c} />
        </mesh>
    );
};

export const Terrain = ({ params: p, progress: t }: Props) => (
    <group scale={0.78} rotation={[0, -0.18, 0]}>
        {[-1, 1].map((side) => (
            <group
                key={side}
                position={[
                    side * 1.05,
                    p.feature === "fault" ? side * 0.42 * t : 0,
                    0,
                ]}
            >
                {indices(p.layers).map((i) =>
                    block(
                        [0, 0.36 - (i * 2) / p.layers, 0],
                        [2.08, 1.95 / p.layers, 2.6],
                        i + 1 === p.highlight
                            ? amber
                            : p.feature === "groundwater" && i === 2
                              ? blue
                              : [
                                    green,
                                    "#b76946",
                                    "#e5bc85",
                                    "#655774",
                                    "#90664c",
                                    "#bfc1bf",
                                ][i],
                        i,
                    ),
                )}
            </group>
        ))}
        {p.feature === "volcano" && (
            <>
                <mesh position={[0, 1.12, 0]}>
                    <cylinderGeometry
                        args={[
                            0.28,
                            1.32,
                            1.2,
                            32,
                            1,
                            false,
                            Math.PI / 4,
                            1.5 * Math.PI,
                        ]}
                    />
                    <meshStandardMaterial color="#9f7560" side={2} />
                </mesh>
                {rod([0, 0.64, 0], [0, 1.43 + 0.3 * t, 0], 0.18, red)}
                {ball([0, 0.07, 1.32], 0.38, red)}
                {rod([0, 0.1, 1.32], [0, 0.64, 1.32], 0.1, red)}
                {rod([0, 0.64, 1.32], [0, 0.64, 0], 0.1, red)}
            </>
        )}
    </group>
);

export const Molecule = ({ params: p, progress: t }: Props) => {
    const water = p.structure === "water",
        crystal = p.structure === "salt";
    const points: Point[] = crystal
        ? indices(27).map((i) => [
              ((i % 3) - 1) * 1.15,
              ((Math.floor(i / 3) % 3) - 1) * 1.15,
              (Math.floor(i / 9) - 1) * 1.15,
          ])
        : water
          ? [
                [0, -0.45, 0],
                ...[-1, 1].map(
                    (s) =>
                        [
                            s * 1.6 * Math.sin((52.25 * Math.PI) / 180),
                            1.6 * Math.cos((52.25 * Math.PI) / 180) - 0.45,
                            0,
                        ] as Point,
                ),
            ]
          : [
                [0, 0, 0],
                [1, 1, 1],
                [1, -1, -1],
                [-1, 1, -1],
                [-1, -1, 1],
            ];
    return (
        <group rotation={[0.2, t * tau * p.turns, 0]}>
            {points.map((q, i) => (
                <group key={i}>
                    {ball(
                        q,
                        crystal ? 0.4 : i ? 0.38 : 0.67,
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
                                  : "#64748b",
                    )}
                    {!crystal && i > 0 && rod(points[0], q, 0.09, pale)}
                </group>
            ))}
        </group>
    );
};

const geo = (lat: number, lon: number, r: number): Point =>
    circle(
        ((90 - lon) * Math.PI) / 180,
        r * Math.cos((lat * Math.PI) / 180),
        r * Math.sin((lat * Math.PI) / 180),
    );
export const Globe = ({ params: p, progress: t }: Props) => (
    <group rotation={[0.2, -tau * t * p.turns, 0]}>
        {ball([0, 0, 0], 1.72, "#2168a9")}
        <mesh>
            <sphereGeometry args={[1.8, 32, 24]} />
            <meshBasicMaterial
                color={blue}
                transparent
                opacity={0.12}
                depthWrite={false}
            />
        </mesh>
        {indices(12).map((i) => (
            <mesh key={i} rotation={[0, (i * Math.PI) / 12, 0]}>
                <torusGeometry args={[1.73, 0.009, 5, 48]} />
                <meshBasicMaterial color="#82beda" />
            </mesh>
        ))}
        {[-60, -30, 0, 30, 60].map((lat) => (
            <mesh
                key={lat}
                rotation={[Math.PI / 2, 0, 0]}
                position={[0, geo(lat, 0, 1.73)[1], 0]}
            >
                <torusGeometry
                    args={[
                        1.73 * Math.cos((lat * Math.PI) / 180),
                        0.012,
                        5,
                        48,
                    ]}
                />
                <meshBasicMaterial color={pale} />
            </mesh>
        ))}
        {rod(
            geo(p.latitude, p.longitude, 1.7),
            geo(p.latitude, p.longitude, 2.08),
            0.03,
            amber,
        )}
        {ball(geo(p.latitude, p.longitude, 2.08), 0.1, red)}
        {p.overlay === "current" &&
            indices(14).map((i) =>
                ball(
                    geo(
                        12 + 7 * Math.sin(t * tau + i * 0.13),
                        -360 * t + i * 4,
                        1.79,
                    ),
                    0.025 + i * 0.003,
                    teal,
                    i,
                ),
            )}
    </group>
);

export const Flow = ({ params: p, progress: t }: Props) => {
    const ref = React.useRef<InstancedMesh>(null);
    React.useLayoutEffect(() => {
        const dot = new Object3D();
        for (let i = 0; i < p.count; i++) {
            const a = i * 2.399963,
                u = (i * 0.41421356 + t * p.speed) % 1,
                v = Math.sin(a),
                w = Math.cos(a);
            if (p.mode === "diffusion")
                dot.position
                    .set(v, w, Math.sin(i * 19))
                    .multiplyScalar(
                        (0.1 + t * 1.45) * (0.5 + (i / p.count) * 0.5),
                    );
            else if (p.mode === "vortex")
                dot.position.set(
                    ...circle(
                        a + tau * t * p.speed,
                        1.3 + 0.38 * v,
                        Math.sin(i) * 0.9,
                    ),
                );
            else if (p.mode === "heat")
                dot.position.set(
                    1.5 * v,
                    3.4 * u - 1.7,
                    w + 0.15 * Math.sin(t * 10 + i),
                );
            else
                dot.position.set(
                    u * 4 - 2,
                    v + 0.36 * Math.sin(6 * u + t * 4),
                    w * 0.65,
                );
            dot.updateMatrix();
            ref.current!.setMatrixAt(i, dot.matrix);
            ref.current!.setColorAt(
                i,
                new Color(p.mode === "heat" ? red : teal).lerp(
                    new Color(pale),
                    u,
                ),
            );
        }
        ref.current!.instanceMatrix.needsUpdate = true;
        if (ref.current!.instanceColor)
            ref.current!.instanceColor.needsUpdate = true;
    }, [p, t]);
    return (
        <instancedMesh
            ref={ref}
            args={[undefined, undefined, p.count]}
            frustumCulled={false}
        >
            <icosahedronGeometry args={[0.05, 0]} />
            <meshStandardMaterial />
        </instancedMesh>
    );
};

export const Cell = ({ params: p, progress: t }: Props) => (
    <group rotation={[0, 0.5 * Math.sin(t * tau), 0]}>
        <mesh>
            <sphereGeometry
                args={[
                    1.84,
                    36,
                    20,
                    p.view === "cutaway" ? Math.PI : 0,
                    p.view === "cutaway" ? Math.PI : tau,
                ]}
            />
            <meshStandardMaterial
                side={2}
                color={teal}
                transparent
                opacity={0.28}
                depthWrite={false}
            />
        </mesh>
        {ball([0, 0, 0], 0.72, p.focus === "nucleus" ? amber : "#756ab9")}
        {ball([0.18, 0.2, 0.54], 0.21, "#443873")}
        {indices(p.count).map((i) => (
            <group
                key={i}
                position={circle(
                    (i * tau) / p.count,
                    1.24,
                    Math.sin(4 * i) * 0.62,
                )}
                rotation={[i, 0.5, i]}
                scale={[1.65, 0.72, 0.81]}
            >
                {ball(
                    [0, 0, 0],
                    0.22,
                    p.focus === "mitochondria" ? amber : red,
                )}
                {indices(3).map((j) =>
                    rod(
                        [j * 0.12 - 0.17, -0.1, 0.2],
                        [j * 0.12 - 0.07, 0.08, 0.2],
                        0.018,
                        pale,
                        j,
                    ),
                )}
            </group>
        ))}
    </group>
);

export const Helix = ({ params: p, progress: t }: Props) => {
    const point = (i: number, s: number): Point => {
        const a = (i * tau) / 10.5 + s * Math.PI;
        const gap =
            p.mode === "unwind" ? Math.max(0, t - i / p.pairs) * 0.94 : 0;
        return [
            0.7 * Math.cos(a) + (s ? -gap : gap),
            3.8 * (i / (p.pairs - 1) - 0.5),
            0.7 * Math.sin(a),
        ];
    };
    return (
        <group rotation={[0, t * tau * p.turns, 0]}>
            {indices(p.pairs).map((i) => (
                <group key={i}>
                    {[0, 1].map((s) => {
                        const a = point(i, s),
                            b = point(i, 1 - s);
                        return (
                            <group key={s}>
                                {ball(
                                    a,
                                    0.085,
                                    i + 1 === p.highlight
                                        ? amber
                                        : s
                                          ? teal
                                          : red,
                                )}
                                {i > 0 &&
                                    rod(
                                        point(i - 1, s),
                                        a,
                                        0.054,
                                        s ? teal : red,
                                    )}
                                {rod(
                                    a,
                                    [
                                        a[0] * 0.51 + b[0] * 0.49,
                                        a[1],
                                        a[2] * 0.51 + b[2] * 0.49,
                                    ],
                                    0.036,
                                    i + 1 === p.highlight
                                        ? amber
                                        : [blue, green, amber, pale][
                                              (i % 2) * 2 + s
                                          ],
                                )}
                            </group>
                        );
                    })}
                </group>
            ))}
        </group>
    );
};

export const Optics = ({ params: p, progress: t }: Props) => {
    const a = (p.angle_deg * Math.PI) / 180,
        b = Math.asin(Math.sin(a) / p.index);
    const lens = p.mode === "lens",
        prism = p.mode === "prism";
    const ray = (x: Point, y: Point, key: number) => {
        const k = (t * 2 + key * 0.18) % 1;
        return (
            <group key={key}>
                {rod(x, y, 0.027, amber)}
                {ball(
                    [
                        x[0] + (y[0] - x[0]) * k,
                        x[1] + (y[1] - x[1]) * k,
                        x[2] + (y[2] - x[2]) * k,
                    ],
                    0.06,
                    pale,
                )}
            </group>
        );
    };
    if (lens)
        return (
            <>
                <mesh scale={[0.23, 1.4, 0.4]}>
                    <sphereGeometry args={[1, 24, 16]} />
                    <meshStandardMaterial
                        color={blue}
                        transparent
                        opacity={0.5}
                    />
                </mesh>
                {[-1, -0.5, 0, 0.5, 1].map((y, i) => (
                    <group key={i}>
                        {ray([-2, y, 0.45], [0, y, 0.45], i)}
                        {ray([0, y, 0.45], [1.6, 0, 0.45], i + 1)}
                    </group>
                ))}
            </>
        );
    if (prism) {
        // Principal section of an equilateral prism, symmetric minimum-deviation path.
        const n = p.index,
            deviation = Math.asin(n * 0.5) - Math.PI / 6;
        const h = 1.2 * Math.cos(Math.PI / 6),
            x = h / Math.sqrt(3);
        return (
            <>
                <mesh rotation={[Math.PI / 2, 0, 0]}>
                    <cylinderGeometry
                        args={[1.2, 1.2, 0.7, 3, 1, false, Math.PI]}
                    />
                    <meshStandardMaterial
                        color={blue}
                        transparent
                        opacity={0.55}
                    />
                </mesh>
                {ray(
                    [-2, -(2 - x) * Math.tan(deviation) + 1.2 - h, 0.4],
                    [-x, 1.2 - h, 0.4],
                    0,
                )}
                {ray([-x, 1.2 - h, 0.4], [x, 1.2 - h, 0.4], 1)}
                {ray(
                    [x, 1.2 - h, 0.4],
                    [2, -(2 - x) * Math.tan(deviation) + 1.2 - h, 0.4],
                    2,
                )}
            </>
        );
    }
    return (
        <>
            {block([0, -0.85, -0.3], [4, 1.7, 0.5], blue)}
            {rod([0, -1.8, 0], [0, 1.8, 0], 0.009, pale)}
            {ray([-2 * Math.sin(a), 2 * Math.cos(a), 0.1], [0, 0, 0.1], 0)}
            {ray(
                [0, 0, 0.1],
                p.mode === "reflection"
                    ? [2 * Math.sin(a), 2 * Math.cos(a), 0.1]
                    : [2 * Math.sin(b), -2 * Math.cos(b), 0.1],
                1,
            )}
        </>
    );
};

export const Fractal = ({ params: p, progress: t }: Props) => {
    const branch = (
        a: Point,
        l: number,
        angle: number,
        d: number,
        key: number,
    ): React.ReactNode => {
        const k = Math.min(1, Math.max(0, t * p.depth - d + 0.65));
        if (k <= 0) return null;
        const b: Point = [
            a[0] + Math.sin(angle) * l * k,
            a[1] + Math.cos(angle) * l * k,
            0,
        ];
        return (
            <group key={key}>
                {rod(a, b, 0.08 * l, d >= p.depth - 2 ? green : amber)}
                {d + 1 < p.depth &&
                    [-1, 1].map((s) =>
                        branch(
                            b,
                            l * p.ratio,
                            angle + (s * p.angle_deg * Math.PI) / 180,
                            d + 1,
                            s,
                        ),
                    )}
            </group>
        );
    };
    return <>{branch([0, -1.55, 0], 1.2, 0, 0, 0)}</>;
};

export const Mechanism = ({ params: p, progress: t }: Props) => {
    const angle = tau * t * p.turns;
    const wheel = (x: number, a: number, c: string, teeth: boolean) => (
        <group position={[x, 0, 0]} rotation={[0, 0, a]}>
            <mesh>
                <torusGeometry args={[0.72, 0.135, 10, 40]} />
                <meshStandardMaterial color={c} />
            </mesh>
            {ball([0, 0, 0], 0.16, c)}
            {indices(4).map((i) =>
                rod(
                    [0, 0, 0],
                    [
                        0.72 * Math.cos((i * Math.PI) / 2),
                        0.72 * Math.sin((i * Math.PI) / 2),
                        0,
                    ],
                    0.065,
                    c,
                    i,
                ),
            )}
            {teeth &&
                indices(14).map((i) => (
                    <group key={i} rotation={[0, 0, (i * tau) / 14]}>
                        {block([0, 0.89, 0], [0.16, 0.22, 0.22], c)}
                    </group>
                ))}
        </group>
    );
    const left = p.focus === "driver" ? amber : teal,
        right = p.focus === "follower" ? amber : teal;
    const crank: Point = [0.72 * Math.cos(angle), 0.72 * Math.sin(angle), 0.18];
    const y = crank[1] + Math.sqrt(1.9 ** 2 - crank[0] ** 2);
    if (p.mode === "piston")
        return (
            <group position={[0, -0.66, 0]}>
                {wheel(0, angle, left, false)}
                {rod(crank, [0, y, 0.18], 0.085, pale)}
                {block([0, y, 0], [1.18, 0.48, 0.58], right)}
            </group>
        );
    if (p.mode === "pulley")
        return (
            <group position={[0, 0.77, 0]}>
                {wheel(0, (0.6 * Math.sin(angle)) / 0.86, left, false)}
                {[-1, 1].map((s) => (
                    <group key={s}>
                        {rod(
                            [s * 0.86, 0, 0],
                            [s * 0.86, -1.5 + s * 0.6 * Math.sin(angle), 0],
                            0.032,
                            pale,
                        )}
                        {block(
                            [s * 0.86, -1.55 + s * 0.6 * Math.sin(angle), 0],
                            [0.51, 0.53, 0.51],
                            s > 0 ? right : red,
                        )}
                    </group>
                ))}
            </group>
        );
    return (
        <>
            {wheel(-0.93, angle, left, true)}
            {wheel(0.93, -angle + Math.PI / 14, right, true)}
        </>
    );
};

export const Landscape = ({ params: p, progress: t }: Props) => (
    <group rotation={[0.32, -0.33 + t * 0.66, 0]}>
        {block([0, -0.5, 0], [4, 0.46, 3.4], "#78aa66")}
        {p.river === "on" && block([0, -0.26, 0], [0.54, 0.06, 3.4], blue)}
        {indices(p.trees).map((i) => (
            <group
                key={i}
                position={[
                    -1.74 + (i % 3) * 0.53,
                    -0.26,
                    Math.floor(i / 3) * 0.52 - 1.32,
                ]}
            >
                {rod([0, 0, 0], [0, 0.5, 0], 0.056, "#814d32")}
                <mesh position={[0, 0.64, 0]}>
                    <coneGeometry args={[0.29, 0.89, 6]} />
                    <meshStandardMaterial color={i % 2 ? green : "#238268"} />
                </mesh>
            </group>
        ))}
        {p.region === "village" &&
            indices(3).map((i) => (
                <group key={i} position={[0.87 + 0.5 * (i % 2), 0, i - 1]}>
                    {block([0, 0, 0], [0.66, 0.54, 0.64], pale)}
                    <mesh position={[0, 0.49, 0]} rotation={[0, 0.785, 0]}>
                        <coneGeometry args={[0.57, 0.46, 4]} />
                        <meshStandardMaterial color={red} />
                    </mesh>
                    {block([0, -0.09, 0.33], [0.16, 0.35, 0.03], "#804733")}
                </group>
            ))}
    </group>
);

export const Graph = ({ params: p, progress: t }: Props) => {
    const points: Point[] = indices(p.nodes).map((i) => {
        if (p.layout === "star" && !i) return [0, 0, 0];
        if (p.layout === "chain")
            return [(4 * i) / (p.nodes - 1) - 2, Math.sin(i * 2) * 0.68, 0];
        const a = (tau * i) / (p.nodes - (p.layout === "star" ? 1 : 0));
        return [1.72 * Math.cos(a), 1.72 * Math.sin(a), 0];
    });
    return (
        <group rotation={[0, 0, 0.12 * Math.sin(t * tau)]}>
            {points.map((q, i) => {
                const start = p.layout === "star" ? 0 : i - 1;
                const active =
                    i > 0 && i <= p.path && i <= Math.ceil(t * p.path);
                return (
                    <group key={i}>
                        {ball(q, active ? 0.16 : 0.12, active ? amber : teal)}
                        {i > 0 &&
                            rod(points[start], q, 0.03, active ? amber : blue)}
                    </group>
                );
            })}
            {p.layout === "ring" &&
                rod(points[0], points[p.nodes - 1], 0.03, blue)}
        </group>
    );
};

const Caption = ({ text }: { text: string }) => {
    const texture = React.useMemo(() => {
        const canvas = document.createElement("canvas");
        canvas.width = 512;
        canvas.height = 96;
        const ctx = canvas.getContext("2d")!;
        ctx.fillStyle = "#11213a";
        ctx.fillRect(0, 0, 512, 96);
        ctx.fillStyle = "white";
        ctx.font = "bold 54px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(text, 256, 69);
        return new CanvasTexture(canvas);
    }, [text]);
    React.useEffect(() => () => texture.dispose(), [texture]);
    return (
        <sprite position={[0, -1.65, 0]} scale={[2.08, 0.39, 1]}>
            <spriteMaterial map={texture} />
        </sprite>
    );
};

export const Compare = ({ params: p, progress: t, models }: Props) => {
    const k = 0.61 / Math.max(1, p.ratio);
    return (
        <group
            position={[
                (p.focus === "left" ? 1 : p.focus === "right" ? -1 : 0) * t,
                0,
                0,
            ]}
        >
            {[-1, 1].map((s, i) => (
                <group key={i} position={[s * 1.09, 0, 0]}>
                    <group
                        scale={k * (i ? p.ratio : 1)}
                        rotation={[0, t * Math.PI, 0]}
                    >
                        <Model
                            key={models?.[i]}
                            hash={models?.[i] ?? ""}
                            part={0}
                        />
                    </group>
                    {p.labels === "on" && (
                        <Caption
                            text={
                                (i ? "B " : "A ") +
                                (i ? p.ratio : 1) +
                                "× (illustr.)"
                            }
                        />
                    )}
                </group>
            ))}
        </group>
    );
};
