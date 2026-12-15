import React from "react";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { COLORS } from "../../common/look";

type Params = { turns: number; color: string };

export const PhoneMockup: React.FC<{ params: Params; progress: number }> = ({ params, progress }) => {
  const body = React.useMemo(() => new RoundedBoxGeometry(2.35, 4.8, 0.24, 3, 0.12), []);
  const angle = progress * params.turns * Math.PI * 2;
  return (
    <group rotation={[-0.08, angle, -0.1]}>
      <mesh geometry={body}>
        <meshStandardMaterial color={COLORS[params.color]} metalness={0.4} roughness={0.3} />
      </mesh>
      <mesh position={[0, 0, 0.125]}>
        <planeGeometry args={[2.12, 4.53]} />
        <meshBasicMaterial color="#101932" />
      </mesh>
      <mesh position={[0, 0.62, 0.14]} rotation={[0, 0, -progress * Math.PI * 2]}>
        <ringGeometry args={[0.53, 0.7, 48, 1, 0, 5.1]} />
        <meshBasicMaterial color="#78ead3" />
      </mesh>
      {[1.55, 1.2, 0.95].map((width, i) => (
        <mesh key={i} position={[width / 2 - 0.78, -0.65 - i * 0.33, 0.14]}>
          <planeGeometry args={[width, 0.1]} />
          <meshBasicMaterial color={i ? "#7c95b7" : "#fff1cc"} />
        </mesh>
      ))}
      {[1.85, 1.32].map(y => (
        <mesh key={y} position={[0.7, y, -0.13]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.22, 0.22, 0.08, 20]} />
          <meshStandardMaterial color="#13203b" />
        </mesh>
      ))}
    </group>
  );
};
