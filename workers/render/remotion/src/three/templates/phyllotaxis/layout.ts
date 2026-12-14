import { smooth } from "../../common/math.ts";

/** Radius of the outermost item, in scene units. The camera in the manifest is set for this. */
export const MAX_RADIUS = 3.2;

export type Item = { x: number; y: number; z: number; theta: number; radius: number; shown: number };

/**
 * Vogel's model: item n (1-based) sits at angle n * angleDeg and radius c * sqrt(n), so the items fill a disc evenly.
 * `y` rises slowly with n, like new growth along a stem. `shown` is 0..1: with sequential reveal item n grows in over a
 * short span starting at its own share of the shot, with `all` every item is there from the first frame.
 * A pure function of its arguments.
 */
export const itemAt = (n: number, count: number, angleDeg: number, reveal: string, progress: number): Item => {
  const theta = (n * angleDeg * Math.PI) / 180;
  const radius = MAX_RADIUS * Math.sqrt(n / count);
  const start = 0.85 * ((n - 1) / count);
  const shown = reveal === "all" ? 1 : smooth(start, start + 0.05, progress);
  return { x: radius * Math.cos(theta), y: 1.4 * (n / count), z: radius * Math.sin(theta), theta, radius, shown };
};
