// What is on screen at one frame. Both renderers (Remotion, HyperFrames) call this
// and only paint the result, so timing cannot differ between them.
// Pure function of (plan, frame): no clock, no randomness.
const FADE = 8; // frames
const ramp = (x) => Math.max(0, Math.min(1, x));
const STOP_WORDS = new Set("a an and are as at be been but by for from in is it its of on or that the their then there these this to was were what when where which with after before into over under ke dan di dari dengan adalah atau yang ini itu untuk pada setelah sebelum saat bagaimana karena jika maka tidak akan bisa dapat dalam oleh para sebuah seekor mereka kita kami kamu saya".split(" "));

const meaningful = (word) => /[\p{L}\p{N}]/u.test(word) && !STOP_WORDS.has(word.toLocaleLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""));

const highlightWords = (words, frame) => {
  const candidates = words.map((word, index) => meaningful(word.word) ? index : -1).filter((index) => index >= 0);
  const active = words.reduce((last, word, index) => word.start <= frame ? index : last, -1);
  let keyword = candidates.filter((index) => index <= active).at(-1) ?? candidates[0] ?? Math.max(0, active);
  if (keyword < 0) keyword = 0;
  const incoming = words[keyword];
  const transition = 4;
  const elapsed = Math.max(0, frame - incoming.start);
  const opacity = ramp(elapsed / transition);
  const outgoing = candidates.filter((index) => index < keyword).at(-1);
  return words.map((word, index) => ({
    word: word.word,
    active: index === active,
    keyword: index === keyword,
    outgoing: index === outgoing && elapsed < transition,
    highlightOpacity: index === keyword ? opacity : index === outgoing ? 1 - opacity : 0,
  }));
};

export const captionWordsAt = (text, progress) => {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const total = words.reduce((sum, word) => sum + Math.max(1, word.length), 0);
  let cursor = 0;
  const timed = words.map((word) => {
    const start = cursor;
    cursor += Math.max(1, word.length);
    return { word, start, end: cursor };
  });
  return highlightWords(timed, ramp(progress) * Math.max(0, total - 1));
};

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
    captions: highlightWords(scene.words.filter((w) => w.chunk === chunk), f),
  };
}

export const COLORS = { paper: "#f6f3ea", ink: "#1c2430", dim: "#4a5568", accent: "#9a3412" };
export const FONT = "DejaVu Sans, Arial, sans-serif";
