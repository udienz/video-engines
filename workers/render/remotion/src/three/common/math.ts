// Pure helpers for 3D templates. Copied (not imported) from project/youtube-shorts (karst-selatan/util.ts),
// which keeps its own copy. hash uses Math.sin, so the last bits may differ between JS engines.
export const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
export const mix = (a: number, b: number, t: number) => a + (b - a) * t;
export const smooth = (a: number, b: number, v: number) => {
  const t = clamp01((v - a) / (b - a));
  return t * t * (3 - 2 * t);
};
export const ease = (t: number) => smooth(0, 1, t);

/** Deterministic pseudo random number in 0..1 for an integer pair and a seed. */
export const hash = (i: number, j = 0, seed = 0) => {
  const s = Math.sin(i * 127.1 + j * 311.7 + seed * 74.7) * 43758.5453;
  return s - Math.floor(s);
};
