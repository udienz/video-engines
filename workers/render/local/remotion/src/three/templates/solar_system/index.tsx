import React from "react";
import { COLORS } from "../../common/look";
import { smooth } from "../../common/math";
import { earthPosition, ORBIT_RADIUS, Phase, SIGNAL_ARRIVAL, signalRadius, TANGENT_START } from "./state";

type Params = { phase: Phase; turns: number };

const OrbitDots: React.FC<{ phase: Phase; turns: number; progress: number }> = ({ phase, turns, progress }) => (
  <group>
    {Array.from({ length: 25 }, (_, i) => {
      const t = (i / 24) * progress;
      const [x, , z] = earthPosition(phase, t, turns);
      return (
        <mesh key={i} position={[x, -0.035, z]}>
          <sphereGeometry args={[0.035, 8, 6]} />
          <meshBasicMaterial color="#adc8e8" transparent opacity={0.42} />
        </mesh>
      );
    })}
  </group>
);

/** A deterministic, explicitly schematic model of sunlight and Earth's orbit. */
export const SolarSystem: React.FC<{ params: Params; progress: number }> = ({ params, progress }) => {
  const { phase, turns } = params;
  const [earthX, , earthZ] = earthPosition(phase, progress, turns);
  const sunOpacity = phase === "orbit" ? 1 : 1 - smooth(0, 0.07, progress);
  const signalActive = phase === "signal" && progress < SIGNAL_ARRIVAL;
  const tangentActive = phase === "tangent" && progress > TANGENT_START;
  const earthLit = phase === "orbit" || (phase === "signal" && progress < SIGNAL_ARRIVAL);
  const waveRadius = signalRadius(progress);

  return (
    <group>
      <mesh rotation={[Math.PI / 2, 0, 0]}>
        <torusGeometry args={[ORBIT_RADIUS, 0.018, 8, 128]} />
        <meshBasicMaterial color="#91a8c6" transparent opacity={0.38} />
      </mesh>
      <OrbitDots phase={phase} turns={turns} progress={progress} />
      <mesh>
        <sphereGeometry args={[1.05, 40, 24]} />
        <meshBasicMaterial color="#ffc45e" transparent opacity={sunOpacity} />
      </mesh>
      {signalActive && (
        <>
          <pointLight color="#ffd78b" intensity={1.8} distance={14} decay={2} />
          {waveRadius > 0.2 && (
            <mesh rotation={[Math.PI / 2, 0, 0]}>
              <torusGeometry args={[waveRadius, 0.045, 8, 96]} />
              <meshBasicMaterial color="#ffe1a8" transparent opacity={0.82} />
            </mesh>
          )}
        </>
      )}
      {phase === "orbit" && <pointLight color="#ffd78b" intensity={2.4} distance={18} decay={2} />}
      <group position={[earthX, 0, earthZ]} rotation={[0.18, progress * Math.PI * 2, 0]}>
        <mesh>
          <sphereGeometry args={[0.48, 32, 20]} />
          {earthLit ? (
            <meshStandardMaterial color="#4d8fd0" roughness={0.75} />
          ) : (
            <meshBasicMaterial color="#17243e" />
          )}
        </mesh>
        <mesh position={[0.26, 0.16, 0.22]} scale={[0.34, 0.13, 0.22]}>
          <sphereGeometry args={[1, 16, 12]} />
          <meshStandardMaterial color={COLORS.teal} roughness={0.9} />
        </mesh>
        <mesh position={[-0.22, -0.05, -0.28]} scale={[0.2, 0.1, 0.16]}>
          <sphereGeometry args={[1, 16, 12]} />
          <meshStandardMaterial color={COLORS.teal} roughness={0.9} />
        </mesh>
        <mesh position={[0.85, 0.12, 0]}>
          <sphereGeometry args={[0.13, 16, 10]} />
          <meshStandardMaterial color="#c7d0d9" roughness={0.8} />
        </mesh>
      </group>
      {tangentActive && <mesh position={[earthX, 0, earthZ]}>
        <sphereGeometry args={[0.72, 20, 12]} />
        <meshBasicMaterial color="#ffc45e" transparent opacity={0.14} />
      </mesh>}
      {phase === "signal" && progress >= SIGNAL_ARRIVAL && <mesh position={[earthX, 0, earthZ]}>
        <sphereGeometry args={[0.68, 20, 12]} />
        <meshBasicMaterial color="#91a8c6" transparent opacity={0.16} />
      </mesh>}
    </group>
  );
};
