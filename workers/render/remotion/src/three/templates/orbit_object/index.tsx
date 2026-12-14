import React from "react";
import { COLORS } from "../../common/look";

type Params = { shape: string; color: string; turns: number };

/** One object turning about its vertical axis; the camera move comes from the plan. Pure function of progress. */
export const OrbitObject: React.FC<{ params: Params; progress: number }> = ({ params, progress }) => {
  const spin = progress * params.turns * Math.PI * 2;
  const geometry =
    params.shape === "icosahedron" ? <icosahedronGeometry args={[1.5, 0]} /> :
    params.shape === "box" ? <boxGeometry args={[2, 2, 2]} /> :
    params.shape === "sphere" ? <sphereGeometry args={[1.5, 48, 24]} /> :
    <torusKnotGeometry args={[1.1, 0.38, 160, 24]} />;
  return (
    <mesh rotation={[0.3, spin, 0]}>
      {geometry}
      <meshStandardMaterial color={COLORS[params.color]} roughness={0.45} metalness={0.15} />
    </mesh>
  );
};
