import React from "react";
import { InstancedMesh, Matrix4 } from "three";
import { COLORS } from "../../common/look";

type Params = { cycles: number; color: string };

export const WaveField: React.FC<{ params: Params; progress: number }> = ({ params, progress }) => {
  const phase = progress * params.cycles * 2 * Math.PI;
  const fill = (mesh: InstancedMesh | null) => {
    if (!mesh) return;
    const matrix = new Matrix4();
    for (let i = 0; i < 625; i++) {
      const x = i % 25 - 12;
      const z = Math.floor(i / 25) - 12;
      const y = 0.48 * Math.sin(x * 0.44 - phase) + 0.32 * Math.sin(z * 0.65 + phase);
      const size = 0.075 + y * 0.045;
      mesh.setMatrixAt(i, matrix.makeScale(size, size, size).setPosition(x / 4, y, z / 4));
    }
    mesh.instanceMatrix.needsUpdate = true;
  };
  return (
    <instancedMesh args={[undefined, undefined, 625]} ref={fill} frustumCulled={false}>
      <icosahedronGeometry args={[1, 0]} />
      <meshStandardMaterial color={COLORS[params.color]} />
    </instancedMesh>
  );
};
