import React from "react";
import { Color, InstancedMesh, Matrix4 } from "three";
import { COLORS } from "../../common/look";
import { hash, smooth } from "../../common/math";

type Props = { params: { floors: number; color: string }; progress: number; seed: number };

export const CityBlocks: React.FC<Props> = ({ params, progress, seed }) => {
  const fill = (mesh: InstancedMesh | null) => {
    if (!mesh) return;
    const matrix = new Matrix4();
    const base = new Color(COLORS[params.color]);
    const tint = new Color("#fff2cc");
    const color = new Color();
    for (let i = 0; i < 49; i++) {
      const x = i % 7 - 3;
      const z = Math.floor(i / 7) - 3;
      const start = 0.04 * (x + z + 6);
      const floors = 1 + Math.floor(hash(x, z, seed) * params.floors);
      const height = 0.24 * (1 + (floors - 1) * smooth(start, start + 0.5, progress));
      matrix.makeScale(0.62, height, 0.62).setPosition(x * 0.87, height / 2, z * 0.87);
      mesh.setMatrixAt(i, matrix);
      mesh.setColorAt(i, color.copy(base).lerp(tint, 0.65 * floors / params.floors));
    }
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  };
  return (
    <group position={[0, -0.8, 0]}>
      <mesh position={[0, -0.1, 0]}>
        <boxGeometry args={[6.3, 0.2, 6.3]} />
        <meshStandardMaterial color="#354967" />
      </mesh>
      <instancedMesh args={[undefined, undefined, 49]} ref={fill} frustumCulled={false}>
        <boxGeometry />
        <meshStandardMaterial />
      </instancedMesh>
    </group>
  );
};
