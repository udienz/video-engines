// The figure vocabulary: primitives placed from a body type, an action and the clock.
// The implementation is `src/shared/scene-3d.js`, drawn by the Remotion 3D compositions and by the
// HyperFrames page, so a limb that moves there moves in both.
import type { Point } from "./state.ts";

type Part = { kind: "sphere" | "box" | "rod"; from: Point; to?: Point; size: Point; color: string };
type Palette = { primary: string; secondary: string; skin: string };

export type { Part, Palette };

export { figurePose } from "../../shared/scene-3d.js";
