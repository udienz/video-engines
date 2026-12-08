import React from "react";
import { useThree } from "@react-three/fiber";
import { cancelRender } from "remotion";
import { Color, DirectionalLight, HemisphereLight, Mesh, MeshStandardMaterial, PerspectiveCamera, Scene, SphereGeometry, WebGLRenderTarget, WebGLRenderer } from "three";
import { applyPose, Pose } from "./camera";

const checked = new WeakSet<WebGLRenderer>();

/**
 * A lost or starved WebGL context draws black frames without any error. Draws a white ball under the same lights
 * into a small buffer and stops the render if it comes out dark. Runs once per renderer.
 */
const assertLit = (gl: WebGLRenderer, template: string) => {
  if (checked.has(gl)) return;
  const scene = new Scene();
  scene.add(new HemisphereLight("#ffffff", "#555555", 1.2), new DirectionalLight("#ffffff", 2));
  scene.add(new Mesh(new SphereGeometry(1, 24, 12), new MeshStandardMaterial({ color: "#ffffff" })));
  const camera = new PerspectiveCamera(40, 1, 0.1, 10);
  camera.position.z = 2.4;
  const size = 16;
  const probe = new WebGLRenderTarget(size, size);
  const before = gl.getRenderTarget();
  gl.setRenderTarget(probe);
  gl.clear();
  gl.render(scene, camera);
  const pixels = new Uint8Array(size * size * 4);
  gl.readRenderTargetPixels(probe, 0, 0, size, size, pixels);
  gl.setRenderTarget(before);
  probe.dispose();
  if (!pixels.some((v, i) => i % 4 !== 3 && v > 24)) cancelRender(new Error(`${template}: the 3D probe frame is black (WebGL context lost or not working)`));
  checked.add(gl);
};

/** Background, camera, and the standard lights of every template. Draws nothing itself. */
export const Stage: React.FC<{ template: string; pose: Pose; background: string; light?: number }> = ({ template, pose, background, light = 1 }) => {
  const gl = useThree((s) => s.gl);
  const scene = useThree((s) => s.scene);
  const camera = useThree((s) => s.camera) as PerspectiveCamera;
  assertLit(gl, template);
  scene.background = new Color(background);
  applyPose(camera, pose);
  return (
    <>
      <hemisphereLight args={["#dcebff", "#3a3328", 1.1 * light]} />
      <directionalLight position={[-6, 8, 6]} intensity={2.2 * light} color="#fff1da" />
      <directionalLight position={[6, -2, -5]} intensity={0.6 * light} color="#9bb8ff" />
    </>
  );
};
