// What is on screen at one frame of a render bundle. Same layout and timing rules as the Remotion
// composition (../remotion/src/index.tsx): a pure function of (props, frame), no clock, no randomness.
// The page paints the result. Clips (bundle version 3) are not drawn here: the worker refuses them
// for this renderer.
const ramp = (x) => Math.max(0, Math.min(1, x));
const lerp = (x, a, b, c, d) => c + (d - c) * ramp((x - a) / (b - a));

// Caption: pieces of at most 7 words, each lasting in proportion to its length.
const chunks = (text) => {
  const words = text.split(/\s+/);
  const out = [];
  for (let i = 0; i < words.length; i += 7) out.push(words.slice(i, i + 7).join(" "));
  return out;
};

// Which caption of a sentence is on screen `into` frames in, and how far that caption is.
// Remotion imports this too (../remotion/src/index.tsx), so both renderers cut captions at the
// same frame: one rule, two pictures.
export const chunkAt = (text, span, into) => {
  const parts = chunks(text);
  const at = (into / span) * text.length;
  let chunkStart = 0;
  let caption = parts[parts.length - 1];
  for (const part of parts) {
    if (chunkStart + part.length + 1 > at) { caption = part; break; }
    chunkStart += part.length + 1;
  }
  return { caption, progress: (at - chunkStart) / Math.max(1, caption.length) };
};

const STOP_WORDS = new Set("a an and are as at be been but by for from in is it its of on or that the their then there these this to was were what when where which with after before into over under ke dan di dari dengan adalah atau yang ini itu untuk pada setelah sebelum saat bagaimana karena jika maka tidak akan bisa dapat dalam oleh para sebuah seekor mereka kita kami kamu saya".split(" "));
const meaningful = (word) => /[\p{L}\p{N}]/u.test(word) && !STOP_WORDS.has(word.toLocaleLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""));
const captionAt = (text, progress) => {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const durations = words.map((word) => Math.max(1, word.length));
  const elapsed = ramp(progress) * Math.max(0, durations.reduce((sum, duration) => sum + duration, 0) - 1);
  let cursor = 0;
  const timed = words.map((word, index) => {
    const start = cursor;
    cursor += durations[index];
    return { word, start, end: cursor };
  });
  const active = timed.reduce((last, word, index) => word.start <= elapsed ? index : last, -1);
  const candidates = timed.map((word, index) => meaningful(word.word) ? index : -1).filter((index) => index >= 0);
  const keyword = candidates.filter((index) => index <= active).at(-1) ?? candidates[0] ?? Math.max(0, active);
  const since = Math.max(0, elapsed - (timed[keyword]?.start ?? 0));
  const opacity = ramp(since / 4);
  const outgoing = candidates.filter((index) => index < keyword).at(-1);
  return timed.map((word, index) => ({
    word: word.word,
    keyword: index === keyword,
    active: index === active,
    outgoing: index === outgoing && since < 4,
    highlightOpacity: index === keyword ? opacity : index === outgoing ? 1 - opacity : 0,
  }));
};

// Black layer of a `dip` transition: fades out at the start of a scene, full black at a shot change.
const dipOpacity = (frame, shots) =>
  shots.reduce((most, shot, i) => {
    if (shot.transition !== "dip" || shot.fade <= 0) return most;
    let o;
    if (i === 0) o = lerp(frame, 0, shot.fade, 1, 0);
    else {
      const half = shot.fade / 2;
      o = frame < shot.start ? lerp(frame, shot.start - half, shot.start, 0, 1) : lerp(frame, shot.start, shot.start + half, 1, 0);
    }
    return Math.max(most, o);
  }, 0);

// How one picture shot is framed `f` frames into its scene; Remotion imports this too. The picture
// fills the frame. A shot that lasts several sentences alternates a wide and a closer framing at
// the sentence starts, so one picture does not stand still; every framing pushes in slowly, and a
// picture wider than the frame is panned (`x`, its object-position in percent). A drawing (SVG) is
// shown whole: its labels must not be cropped.
const VIEW_SECONDS = 2.5;
export const pictureView = (shot, cues, f, fps) => {
  const whole = String(shot.image ?? "").toLowerCase().endsWith(".svg");
  if (whole || shot.motion !== "slow_push") return { scale: 1, x: 50, whole };
  const least = VIEW_SECONDS * fps, end = shot.start + shot.frames;
  const starts = [shot.start];
  for (const cue of cues ?? []) {
    if (cue.start - starts.at(-1) >= least && end - cue.start >= least) starts.push(cue.start);
  }
  const n = Math.max(0, starts.findLastIndex((start) => f >= start));
  const from = starts[n], to = starts[n + 1] ?? end;
  return {
    scale: (n % 2 ? 1.2 : 1) + lerp(f, from, to, 0, 0.06),
    x: lerp(f, shot.start, end, 40, 60),
    whole,
  };
};

export function frameState(props, frame) {
  // The scene on screen, and where it starts. Past the end, the last scene holds its last frame.
  let from = 0;
  let scene = props.scenes[props.scenes.length - 1];
  let found = false;
  for (const s of props.scenes) {
    if (frame < from + s.frames) { scene = s; found = true; break; }
    from += s.frames;
  }
  if (!found) from -= scene.frames;
  const f = Math.max(0, Math.min(scene.frames - 1, frame - from));
  const shots = scene.shots ?? [];
  const shot = shots.find((s) => f < s.start + s.frames) ?? shots[shots.length - 1];
  const cue = scene.cues?.find((c) => f < c.start + c.frames) ?? scene.cues?.[scene.cues.length - 1];
  const text = cue?.text ?? scene.narration;
  const span = cue?.frames ?? scene.frames;
  const into = Math.max(0, Math.min(f - (cue?.start ?? 0), span - 1));
  // The same caption timing the Remotion composition uses (chunkAt is shared).
  const { caption, progress: captionProgress } = chunkAt(text, span, into);
  const each = scene.frames / Math.max(1, scene.images.length);
  return {
    scene: scene.id,
    // Which shot is on screen and where its own clock stands: a template shot is drawn by the 3D
    // layer from these, at the millisecond the Remotion composition passes it.
    shotIndex: shots.indexOf(shot),
    shotFrame: shot ? Math.max(0, f - shot.start) : 0,
    template: shot?.template ?? null,
    headline: shot?.screenText ?? scene.screenText,
    caption,
    captionWords: captionAt(caption, captionProgress),
    // Every shot of the scene, whether it shows an image or a clip. A clip names its file and the
    // frame of itself to show: past its end the last frame is held, as Remotion's ClipPlayer freezes.
    shots: shots.map((s) => {
      const shot = { image: s.image, clip: s.clip, opacity: 0, scale: 1, x: 50, playhead: 0 };
      if (s.clip) {
        shot.playhead = Math.min(Math.max(0, f - s.start), Math.max(0, (s.clipFrames ?? 1) - 1)) / props.fps;
      }
      if (f < s.start) return shot;
      const o = f - s.start;
      const view = s.image ? pictureView(s, scene.cues, f, props.fps) : null;
      return {
        ...shot,
        opacity: s.transition === "crossfade" && s.fade > 0 ? lerp(o, 0, s.fade, 0, 1) : 1,
        scale: view ? view.scale : s.motion === "slow_push" ? lerp(o, 0, s.frames, 1, 1.06) : 1,
        x: view ? view.x : 50,
      };
    }),
    dip: shots.length ? dipOpacity(f, shots) : 0,
    images: scene.images.map((image, i) => ({ image, opacity: i === 0 ? 1 : lerp(f, i * each - 8, i * each + 8, 0, 1) })),
  };
}

export { captionAt };
