export const ORBIT_RADIUS = 5;
export const SIGNAL_ARRIVAL = 0.82;
export const TANGENT_START = 0.18;

export type Phase = "orbit" | "signal" | "tangent";
export type Position = [number, number, number];

const orbitPosition = (progress: number, turns: number): Position => {
  const angle = progress * turns * Math.PI * 2 - Math.PI / 2;
  return [ORBIT_RADIUS * Math.cos(angle), 0, ORBIT_RADIUS * Math.sin(angle)];
};

/** Schematic positions; distances and time are illustrative, not to scale. */
export const earthPosition = (phase: Phase, progress: number, turns: number): Position => {
  const transition = phase === "signal" ? SIGNAL_ARRIVAL : phase === "tangent" ? TANGENT_START : 1;
  if (progress <= transition) return orbitPosition(progress, turns);
  const start = orbitPosition(transition, turns);
  const angle = transition * turns * Math.PI * 2 - Math.PI / 2;
  const speed = ORBIT_RADIUS * turns * Math.PI * 2;
  const distance = speed * (progress - transition);
  return [start[0] - Math.sin(angle) * distance, 0, start[2] + Math.cos(angle) * distance];
};

export const signalRadius = (progress: number): number => ORBIT_RADIUS * Math.min(1, Math.max(0, progress / SIGNAL_ARRIVAL));
