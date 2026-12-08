// What is on screen at one frame. Both renderers (Remotion, HyperFrames) call this
// and only paint the result, so timing cannot differ between them.
// Pure function of (plan, frame): no clock, no randomness.
const FADE = 8; // frames
const ramp = (x) => Math.max(0, Math.min(1, x));

export function frameState(plan, frame) {
  const scenes = plan.scenes;
  const scene = scenes.find((s) => frame >= s.start_frame && frame < s.start_frame + s.frames) ?? scenes[scenes.length - 1];
  const f = Math.max(0, Math.min(scene.frames - 1, frame - scene.start_frame));
  const count = scene.images.length;
  const slot = count ? scene.frames / count : scene.frames;
  const index = Math.min(count - 1, Math.floor(f / slot));
  const within = f - index * slot;
  // A scene with 3D shots (plan.json `shots`) shows the shot that covers this frame; outside every shot the
  // pictures show as usual. Scenes without `shots` take exactly the old path.
  const shot = (scene.shots ?? []).find((x) => f >= x.from && f < x.from + x.frames);
  const three = shot ? { ...shot, scene: scene.id, local: f - shot.from, progress: shot.frames > 1 ? (f - shot.from) / (shot.frames - 1) : 0 } : null;
  const images = scene.images.map((src, i) => ({
    src,
    opacity: i === index ? ramp(within / FADE) : i === index - 1 ? 1 - ramp(within / FADE) : 0,
  }));
  let active = -1;
  scene.words.forEach((w, i) => { if (w.start <= f) active = i; });
  const chunk = scene.words[Math.max(active, 0)]?.chunk ?? 0;
  return {
    scene: scene.id,
    zoom: 1 + 0.03 * (f / scene.frames),
    images,
    three,
    headline: scene.screen_text,
    headlineOpacity: ramp((f - 6) / FADE),
    captions: scene.words.filter((w) => w.chunk === chunk).map((w) => ({ word: w.word, active: scene.words.indexOf(w) === active })),
  };
}

export const COLORS = { paper: "#f6f3ea", ink: "#1c2430", dim: "#4a5568", accent: "#9a3412" };
export const FONT = "DejaVu Sans, Arial, sans-serif";
