// Camera framing for a plan camera, and the pure helpers the 3D templates share.
// Both live in `src/shared/scene-3d.js` so the HyperFrames page frames a shot exactly the way this
// renderer does; the types stay here, where the compositions read them.
import type { PerspectiveCamera } from "three";

export type V3 = [number, number, number];
export type Pose = { pos: V3; target: V3; fov: number };
export type CameraSpec = {
    move: "orbit" | "dolly" | "fly" | "static";
    from?: Record<string, any>;
    to?: Record<string, any>;
    ease?: "linear" | "smooth";
};

export { applyPose, poseAt } from "../../shared/scene-3d.js";
