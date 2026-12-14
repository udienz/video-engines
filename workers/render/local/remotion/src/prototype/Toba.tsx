import React from "react";
import { useCurrentFrame } from "remotion";

export type TobaPlan = { toba: true; environment: string; actors: Record<string, string[]> };
type Cue = { start: number; frames: number };
const clamp = (x: number) => Math.min(1, Math.max(0, x));
const ink = "#352437";
const skin = "#dc905a";

function Fish({ x, y, t }: { x: number; y: number; t: number }) {
    return (
        <g transform={`translate(${x} ${y}) rotate(${15 * Math.sin(t * 5)})`}>
            <path fill="#ed6a25" d="M18 0L39 -17Q34 0 39 17Z M-9 -9L9 -23L16 -6" />
            <ellipse rx="26" ry="15" fill="#ffbc37" />
            <path d="M-4 0Q3 0 12 9Q-2 12 -4 0" fill="#ea602c" />
            <circle cx="-15" cy="-3" r="4" fill={ink} />
        </g>
    );
}

function Actor({
    name,
    action,
    x,
    y,
    t,
    u,
    flip,
    tense,
}: {
    name: string;
    action: string;
    x: number;
    y: number;
    t: number;
    u: number;
    flip: boolean;
    tense: boolean;
}) {
    const child = name === "samosir",
        mother = name === "putri";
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
    return (
        <g
            transform={`translate(${x} ${y}) scale(${(flip ? -1 : 1) * (child ? 0.73 : 1)} ${child ? 0.73 : 1})`}
        >
            <ellipse rx="41" ry="7" fill="#182639" opacity=".22" />
            <g
                transform={`translate(0 ${-7 * Math.abs(step) + 2 * Math.sin(3 * t) - (action === "startle" ? 22 * Math.sin(Math.PI * u) : 0)}) rotate(${lean} 0 -40)`}
            >
                {[-1, 1].map((i) => (
                    <g key={i} transform={`translate(${i * 10} -42) rotate(${i * step * 34})`}>
                        <path d="M0 0V35" stroke="#442e44" strokeWidth="16" />
                        <path d="M-7 32Q18 30 15 42H-8Z" fill={ink} />
                    </g>
                ))}
                {mother && <rect x="-40" y="-148" width="69" height="103" rx="30" fill={ink} />}
                <path d="M-19 -94Q0 -106 20 -92L32 -32H-32Z" fill={color} />
                <path d="M-27 -47H27M-29 -40H29M-18 -91L19 -54" stroke="#ffdb91" strokeWidth="4" />
                <g transform={`translate(9 -83) rotate(${arm})`}>
                    <path d="M0 0H42" stroke={skin} strokeWidth="14" strokeLinecap="round" />
                    <path d="M0 0H21" stroke={color} strokeWidth="20" strokeLinecap="round" />
                    {action === "fish" && (
                        <path
                            d="M40 5L102 -108Q143 -57 155 55"
                            stroke="#583632"
                            strokeWidth="3"
                            fill="none"
                        />
                    )}
                    {((["give", "eat", "walk"].includes(action) &&
                        !(action === "give" && u > 0.7 && mother)) ||
                        (action === "receive" && u > 0.7)) && (
                        <g transform="translate(42 -4)">
                            <path d="M-22 0Q0 -32 22 0" fill="#fff3ca" />
                            <path d="M-24 0H24L13 16H-13Z" fill="#86462b" />
                        </g>
                    )}
                </g>
                <g
                    transform={`translate(0 -124) rotate(${action === "nod" ? 12 * Math.sin(t * 7) : 4 * Math.sin(t * 2)})`}
                >
                    <circle cy="-5" r="39" fill={ink} />
                    {mother && <circle cx="-24" cy="-35" r="18" fill={ink} />}
                    <ellipse cx="6" rx="34" ry="35" fill={skin} />
                    <path d="M-32 6Q-50 -53 11 -42Q39 -40 41 -14Q16 -9 -6 -22L-21 6Z" fill={ink} />
                    {!mother && (
                        <path
                            d="M-37 -24L38 -30L41 -19L-36 -12L-54 -2L-44 -22Z"
                            fill={child ? "#138582" : "#c13f39"}
                        />
                    )}
                    {mother && <circle cx="-29" cy="-16" r="9" fill="#ffd966" />}
                    {[-3, 26].map((i) => (
                        <ellipse key={i} cx={i} cy="2" rx="4" ry={t % 3 < 0.12 ? 1 : 6} fill={ink} />
                    ))}
                    {talk ? (
                        <ellipse cx="13" cy="19" rx="8" ry={5 + 4 * Math.sin(t * 23)} fill={ink} />
                    ) : (
                        <path
                            d={tense ? "M5 21Q13 12 21 21" : "M5 16Q13 24 21 16"}
                            fill="none"
                            stroke={ink}
                            strokeWidth="3"
                        />
                    )}
                    {angry && <path d="M-10 -12L6 -6M20 -6L34 -12" stroke={ink} strokeWidth="5" />}
                    {tense && !angry && (
                        <path
                            d="M-11 -7Q-3 -8 4 -14M19 -14Q25 -8 34 -7"
                            stroke={ink}
                            strokeWidth="4"
                            fill="none"
                            strokeLinecap="round"
                        />
                    )}
                    {crying &&
                        [-4, 26].map((i) => (
                            <ellipse
                                key={i}
                                cx={i}
                                cy={10 + ((t * 38 + i + 5) % 19)}
                                rx="3"
                                ry="5"
                                fill="#b2efff"
                            />
                        ))}
                </g>
            </g>
        </g>
    );
}

export function Toba({ plan, cues, frames }: { plan: TobaPlan; cues: Cue[]; frames: number }) {
    const f = useCurrentFrame(),
        t = f / 30,
        p = f / frames;
    const idx = Math.max(0, cues.filter((c) => f >= c.start).length - 1);
    const u = clamp((f - cues[idx].start) / cues[idx].frames);
    const e = plan.environment,
        lake = e === "lake",
        hill = e === "hill",
        river = e.startsWith("river");
    const village = ["village", "yard", "kitchen"].includes(e);
    const water = lake ? 470 - 185 * clamp(p * 1.8) : hill ? 660 - 130 * p : 462;
    return (
        <svg width="360" height="640" viewBox="0 0 360 640">
            <defs>
                <linearGradient id="sky" x2="0" y2="1">
                    <stop stopColor={hill ? "#293750" : "#398fac"} />
                    <stop offset=".55" stopColor={hill ? "#9cb3bb" : "#ffe4aa"} />
                </linearGradient>
                <linearGradient id="blue" x2="0" y2="1">
                    <stop stopColor="#4ec7bd" />
                    <stop offset="1" stopColor="#124966" />
                </linearGradient>
            </defs>
            <rect width="360" height="640" fill="url(#sky)" />
            {!hill && <circle cx={248 - 30 * p} cy={175 + 15 * p} r="48" fill="#fff1bb" />}
            {[0, 1, 2].map((i) => (
                <path
                    key={i}
                    transform={`translate(${-25 + p * 8 * (i + 1)} ${i * 42})`}
                    fill={["#6d9f9a", "#367b77", "#255958"][i]}
                    d={
                        i === 1
                            ? "M-60 302Q83 283 207 190Q290 258 450 179V470H-60Z"
                            : "M-60 165Q100 172 190 284Q340 214 450 273V470H-60Z"
                    }
                />
            ))}
            <path d="M0 349Q190 305 360 347V640H0Z" fill="#90ad53" />
            {village && (
                <g transform={`translate(${-15 * p} 0)`}>
                    <path d="M36 268H298V410H36Z" fill="#9b5334" />
                    <path d="M0 163Q151 290 340 156L290 285H47Z" fill="#542e36" />
                    <path
                        d="M12 179Q152 306 328 173M43 288H300M43 300H300"
                        fill="none"
                        stroke="#edac51"
                        strokeWidth="7"
                    />
                    <path
                        d="M135 313H193V410H135Z M58 316H102V361H58Z M223 316H267V361H223Z"
                        fill="#332537"
                    />
                </g>
            )}
            <path d="M0 412Q182 374 360 410V640H0Z" fill="#c7bd67" />
            <path d="M0 572Q279 477 142 391Q352 491 179 640H0Z" fill="#eec27d" />
            {(lake || hill || river) && (
                <g transform={`translate(0 ${water})`}>
                    <rect width="360" height="400" fill="url(#blue)" />
                    {Array.from({ length: 42 }, (_, i) => (
                        <path
                            key={i}
                            d={`M${((i * 79 + t * 12) % 430) - 66} ${i * 9}h${19 + (i % 5) * 8}`}
                            stroke="#a2e4d5"
                            strokeWidth="3"
                            opacity=".65"
                        />
                    ))}
                </g>
            )}
            {(hill || lake) && (
                <path
                    d={lake ? "M18 400Q186 232 342 400Q145 436 18 400" : "M0 480Q224 457 360 234V525H0Z"}
                    fill="#547e41"
                    stroke="#92ad4f"
                    strokeWidth="9"
                />
            )}
            <g transform={`translate(180 350) scale(${1 + p * 0.05}) translate(-180 -350)`}>
                {Object.entries(plan.actors).map(([name, list]) => {
                    const action = list[idx],
                        child = name === "samosir";
                    if (name === "ikan-emas")
                        return (
                            <Fish
                                key={name}
                                t={t}
                                x={300 - 72 * p}
                                y={idx ? 480 - 181 * Math.sin(Math.PI * u) : 504 + 10 * Math.sin(t * 4)}
                            />
                        );
                    const x = child
                        ? lake
                            ? 180
                            : hill
                              ? idx
                                  ? 160 + 135 * u
                                  : 160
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
                    return (
                        <g key={name}>
                            {magic && u < 0.56 && <Fish x={x} y={426 - u * 180} t={t} />}
                            <g
                                opacity={
                                    magic
                                        ? clamp((u - 0.4) * 6)
                                        : child && list.includes("smile")
                                          ? clamp((p - 0.32) * 8)
                                          : 1
                                }
                            >
                                <Actor
                                    name={name}
                                    action={action}
                                    x={x}
                                    y={y}
                                    t={t}
                                    u={u}
                                    tense={
                                        hill || lake || e === "field" || (e === "yard" && !plan.actors.toba)
                                    }
                                    flip={hill && child ? !idx : x > 190 && !hill && e !== "trail"}
                                />
                            </g>
                            {magic &&
                                Array.from({ length: 24 }, (_, i) => (
                                    <circle
                                        key={i}
                                        cx={x + 69 * Math.cos(i * 7 + t * 4)}
                                        cy={445 - ((u * 300 + i * 19) % 225)}
                                        r={4 + 3 * Math.sin(i + t * 8)}
                                        fill="#fff2a6"
                                    />
                                ))}
                        </g>
                    );
                })}
            </g>
            {hill &&
                Array.from({ length: 95 }, (_, i) => (
                    <path
                        key={i}
                        d={`M${(i * 73 - 90 * t + 1080) % 390} ${((i * 37 + t * 500) % 680) - 40}l-7 28`}
                        stroke="#dcf5ff"
                        strokeWidth="2"
                        opacity=".63"
                    />
                ))}
            {[0, 1].map((i) => (
                <g
                    key={i}
                    transform={`translate(${i * 360} 640) scale(${1 - 2 * i} 1) rotate(${3 * Math.sin(t)})`}
                >
                    <path d="M0 0V-155Q46 -118 30 -47Q71 -108 125 -76L62 -25Q114 -48 155 0Z" fill="#123f42" />
                    <path d="M0 0Q12 -74 81 -121Q58 -50 0 0" fill="#246658" />
                </g>
            ))}
        </svg>
    );
}
