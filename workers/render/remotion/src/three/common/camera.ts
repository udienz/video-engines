import { PerspectiveCamera, Vector3 } from "three";
import { ease, mix } from "./math.ts";

export type V3 = [number, number, number];
export type Pose = { pos: V3; target: V3; fov: number };
export type CameraSpec = { move: "orbit" | "dolly" | "fly" | "static"; from?: Record<string, any>; to?: Record<string, any>; ease?: "linear" | "smooth" };

const lerp3 = (a: V3, b: V3, t: number): V3 => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)];

/**
 * Camera pose at progress t (0..1) for a plan camera. A camera without `from` falls back to the template default,
 * so a template always has a usable view. orbit: from/to {angle, dist, height, target}; dolly and fly: from/to
 * {pos, target}; static: from only. Every value is a pure function of t.
 */
export const poseAt = (spec: CameraSpec | undefined, fallback: CameraSpec, t: number): Pose => {
  const cam = spec && spec.from ? spec : fallback;
  const k = cam.ease === "linear" ? t : ease(t);
  const from = cam.from ?? {};
  const to = cam.to ?? from;
  if (cam.move === "orbit") {
    const target: V3 = lerp3(from.target ?? [0, 0, 0], to.target ?? from.target ?? [0, 0, 0], k);
    const angle = mix(from.angle ?? 0, to.angle ?? from.angle ?? 0, k);
    const dist = mix(from.dist ?? 8, to.dist ?? from.dist ?? 8, k);
    const height = mix(from.height ?? 1, to.height ?? from.height ?? 1, k);
    return { pos: [target[0] + Math.sin(angle) * dist, target[1] + height, target[2] + Math.cos(angle) * dist], target, fov: from.fov ?? 32 };
  }
  const pos = cam.move === "static" ? (from.pos ?? [0, 0, 8]) : lerp3(from.pos ?? [0, 0, 8], to.pos ?? from.pos ?? [0, 0, 8], k);
  const target = cam.move === "static" ? (from.target ?? [0, 0, 0]) : lerp3(from.target ?? [0, 0, 0], to.target ?? from.target ?? [0, 0, 0], k);
  return { pos, target, fov: from.fov ?? 32 };
};

export const applyPose = (camera: PerspectiveCamera, p: Pose) => {
  camera.position.set(...p.pos);
  camera.fov = p.fov;
  camera.near = 0.1;
  camera.far = 400;
  camera.up.set(0, 1, 0);
  camera.lookAt(new Vector3(...p.target));
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld();
};
