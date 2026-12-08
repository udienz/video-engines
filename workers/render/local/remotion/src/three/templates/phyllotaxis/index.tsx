import React from "react";
import { Color, Matrix4, Quaternion, Vector3, InstancedMesh } from "three";
import { COLORS } from "../../common/look";
import { itemAt, MAX_RADIUS } from "./layout.ts";

type Params = { angle_deg: number; count: number; item: string; reveal: string; color: string };

const UP = new Vector3(0, 1, 0);

/**
 * Leaves or seeds placed one by one around a stem, each turned by `angle_deg` from the one before (phyllotaxis).
 * Newer items are lighter, so the spirals the angle makes are easy to follow. The camera comes from the plan.
 * Pure function of progress: the matrices are set again on every render.
 */
export const Phyllotaxis: React.FC<{ params: Params; progress: number }> = ({ params, progress }) => {
  const n = params.count;
  const size = Math.min(0.9, (MAX_RADIUS / Math.sqrt(n)) * 1.05);
  const base = new Color(COLORS[params.color]);
  const light = new Color("#ffffff");
  const fill = (mesh: InstancedMesh | null) => {
    if (!mesh) return;
    const matrix = new Matrix4();
    const rotation = new Quaternion();
    const color = new Color();
    for (let i = 1; i <= n; i++) {
      const it = itemAt(i, n, params.angle_deg, params.reveal, progress);
      rotation.setFromAxisAngle(UP, -it.theta);
      const s = size * it.shown;
      const scale = params.item === "seed" ? new Vector3(s * 0.55, s * 0.55, s * 0.55) : new Vector3(s * 1.0, s * 0.12, s * 0.5);
      matrix.compose(new Vector3(it.x, it.y, it.z), rotation, scale);
      mesh.setMatrixAt(i - 1, matrix);
      mesh.setColorAt(i - 1, color.copy(base).lerp(light, 0.55 * (i / n)));
    }
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  };
  return (
    <group>
      <mesh position={[0, 0.7, 0]}>
        <cylinderGeometry args={[0.06, 0.06, 1.6, 12]} />
        <meshStandardMaterial color="#7d8ea3" roughness={0.6} />
      </mesh>
      <instancedMesh key={`${n}-${params.item}`} ref={fill} args={[undefined, undefined, n]}>
        <sphereGeometry args={[1, 16, 10]} />
        <meshStandardMaterial roughness={0.5} metalness={0.05} />
      </instancedMesh>
    </group>
  );
};
