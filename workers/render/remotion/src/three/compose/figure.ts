import type { Point } from "./state.ts";

type Part = { kind: "sphere" | "box" | "rod"; from: Point; to?: Point; size: Point; color: string };
type Palette = { primary: string; secondary: string; skin: string };

export function figurePose(
    body: string, palette: Palette, face: boolean, accessory: string, action = "idle", seconds = 0
): Part[] {
    const parts: Part[] = [];
    const sphere = (from: Point, size: Point, color: string) =>
        parts.push({ kind: "sphere", from, size, color });
    const box = (from: Point, size: Point, color: string) =>
        parts.push({ kind: "box", from, size, color });
    const rod = (from: Point, to: Point, radius: number, color: string) =>
        parts.push({ kind: "rod", from, to, size: [radius, 1, radius], color });

    const gait = action === "walk" ? 0.13 : action === "run" ? 0.24 : 0;
    const step = gait * Math.sin(seconds * (action === "run" ? 15 : 9));
    const lift = action === "jump" ? 0.25 * Math.abs(Math.sin(seconds * 5)) : 0;
    const sit = action === "sit" ? -0.16 : 0;
    const torsoY = (body === "biped" ? 0.55 : 0.39) + lift + sit;
    sphere([0, torsoY, 0], body === "biped" ? [0.17, 0.24, 0.12] : [0.29, 0.16, 0.15], palette.primary);
    const head: Point = body === "biped" ? [0.02, torsoY + 0.25, 0] : [0.28, torsoY + 0.13, 0];
    if (action === "look") head[0] += 0.05 * Math.sin(seconds * 3);
    sphere(head, [0.12, 0.13, 0.12], palette.skin);
    if (face) {
        sphere([head[0] + 0.06, head[1] + 0.035, 0.105], [0.027, 0.028, 0.017], "#151823");
        if (action === "talk") sphere(
            [head[0] + 0.095, head[1] - 0.05, 0.067],
            [0.023, 0.01 + 0.02 * Math.abs(Math.sin(seconds * 18)), 0.024],
            palette.secondary,
        );
    }
    if (accessory === "hat") box([head[0], head[1] + 0.13, 0], [0.29, 0.07, 0.29], palette.secondary);
    if (accessory === "backpack" || accessory === "cape")
        box([-0.13, torsoY - (accessory === "cape" ? 0.11 : 0), -0.11],
            [0.17, accessory === "cape" ? 0.37 : 0.2, 0.08], palette.secondary);
    if (accessory === "glasses")
        box([head[0] + 0.055, head[1] + 0.035, 0.119], [0.14, 0.036, 0.024], palette.secondary);

    if (body === "biped" || body === "quadruped") {
        const hips = body === "biped" ? [0] : [-0.17, 0.17];
        hips.forEach((x, index) => {
            for (const side of [-1, 1]) {
                const swing = step * side * (-1) ** index;
                rod([x, torsoY - 0.09, side * 0.08],
                    [x + swing + (action === "sit" ? 0.18 : 0), 0.05 + lift + Math.max(0, swing / 2), side * 0.11],
                    0.035, palette.secondary);
            }
        });
    }
    if (body === "biped") {
        for (const side of [-1, 1]) {
            const arm: Point = [step * -side, torsoY - 0.18, side * 0.18];
            if (side === 1 && action === "wave")
                arm.splice(0, 3, 0.06 + 0.1 * Math.sin(seconds * 10), torsoY + 0.29, 0.16);
            if (action === "point" || action === "carry")
                arm.splice(0, 3, 0.29, torsoY + (action === "point" ? 0.11 : -0.05), side * 0.18);
            rod([0, torsoY + 0.1, side * 0.11], arm, 0.032, palette.skin);
        }
    }
    if (body === "bird") {
        for (const side of [-1, 1]) {
            const flap = 0.18 * Math.sin(seconds * 9);
            rod([0, torsoY, side * 0.1], [-0.1, torsoY + flap, side * 0.41],
                0.063, palette.secondary);
        }
    }
    if (action === "fall") {
        const angle = Math.min(seconds * 2, Math.PI / 2);
        const turn = ([x, y, z]: Point): Point => [
            x * Math.cos(angle) + y * Math.sin(angle),
            y * Math.cos(angle) - x * Math.sin(angle), z,
        ];
        return parts.map((part) => ({ ...part, from: turn(part.from), to: part.to && turn(part.to) }));
    }
    return parts;
}
