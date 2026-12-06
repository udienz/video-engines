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
  const parts = chunks(text);
  const span = cue?.frames ?? scene.frames;
  const into = Math.max(0, Math.min(f - (cue?.start ?? 0), span - 1));
  let seen = 0;
  const at = (into / span) * text.length;
  const caption = parts.find((p) => (seen += p.length + 1) > at) ?? parts[parts.length - 1];
  const each = scene.frames / Math.max(1, scene.images.length);
  return {
    scene: scene.id,
    headline: shot?.screenText ?? scene.screenText,
    caption,
    shots: shots.map((s) => {
      if (f < s.start) return { image: s.image, opacity: 0, scale: 1 };
      const o = f - s.start;
      return {
        image: s.image,
        opacity: s.transition === "crossfade" && s.fade > 0 ? lerp(o, 0, s.fade, 0, 1) : 1,
        scale: s.motion === "slow_push" ? lerp(o, 0, s.frames, 1, 1.06) : 1,
      };
    }),
    dip: shots.length ? dipOpacity(f, shots) : 0,
    images: scene.images.map((image, i) => ({ image, opacity: i === 0 ? 1 : lerp(f, i * each - 8, i * each + 8, 0, 1) })),
  };
}
