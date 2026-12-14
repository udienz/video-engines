import React from "react";
import { COLORS } from "../../common/look";
import { hash, smooth } from "../../common/math";

type Params = { parts: number; spread: number; color: string };

/** Parts stacked on one axis move apart through the first half of the shot and rejoin through the second. */
export const ExplodedAssembly: React.FC<{ params: Params; progress: number; seed: number }> = ({ params, progress, seed }) => {
  const apart = smooth(0, 0.5, progress) * (1 - smooth(0.5, 1, progress));
  const n = params.parts;
  return (
    <group rotation={[0, progress * Math.PI * 0.5, 0]}>
      {Array.from({ length: n }, (_, i) => {
        const level = i - (n - 1) / 2;
        const side = (hash(i, 1, seed) - 0.5) * 2; // fixed sideways drift per part, from the seed
        const radius = 0.7 + 0.5 * hash(i, 2, seed);
        const height = 0.5 + 0.25 * hash(i, 3, seed);
        const gap = apart * params.spread * 1.6;
        return (
          <mesh key={i} position={[side * gap * 0.8, level * (height + 0.05) + level * gap, 0]}>
            <cylinderGeometry args={[radius, radius, height, 32]} />
            <meshStandardMaterial color={COLORS[params.color]} roughness={0.4} metalness={0.3} />
          </mesh>
        );
      })}
    </group>
  );
};
