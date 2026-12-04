import React from "react";
import {AbsoluteFill, Audio, Composition, Img, Sequence, interpolate, registerRoot, staticFile, useCurrentFrame} from "remotion";

type Cue = {text: string; start: number; frames: number};
type Scene = {id: string; narration: string; screenText: string; images: string[]; audio: string; frames: number; cues?: Cue[]};
type Props = {title: string; width: number; height: number; fps: number; scenes: Scene[]};

const font = "DejaVu Sans, Noto Sans, sans-serif";

// Subtitle: potongan paling banyak 7 kata, lamanya sebanding dengan panjang potongan.
// Bila suara memberi waktu tiap kalimat (`cues`), potongan mengikuti kalimatnya; bila tidak,
// potongan tersebar di seluruh adegan menurut panjang teks.
const chunks = (text: string) => {
  const words = text.split(/\s+/);
  const out: string[] = [];
  for (let i = 0; i < words.length; i += 7) out.push(words.slice(i, i + 7).join(" "));
  return out;
};

const SceneView: React.FC<{scene: Scene}> = ({scene}) => {
  const frame = useCurrentFrame();
  const each = scene.frames / scene.images.length;
  const cue = scene.cues?.find((c) => frame < c.start + c.frames) ?? scene.cues?.[scene.cues.length - 1];
  const text = cue?.text ?? scene.narration;
  const parts = chunks(text);
  const span = cue?.frames ?? scene.frames;
  const into = Math.max(0, Math.min(frame - (cue?.start ?? 0), span - 1));
  let seen = 0;
  const at = (into / span) * text.length;
  const caption = parts.find((p) => (seen += p.length + 1) > at) ?? parts[parts.length - 1];
  return (
    <AbsoluteFill style={{backgroundColor: "#0b1020", color: "#e8ecf6", fontFamily: font}}>
      <div style={{position: "absolute", top: 150, left: 60, right: 60, fontSize: 40, textAlign: "center"}}>{scene.screenText}</div>
      {scene.images.map((image, i) => {
        const opacity = i === 0 ? 1 : interpolate(frame, [i * each - 8, i * each + 8], [0, 1], {extrapolateLeft: "clamp", extrapolateRight: "clamp"});
        return <Img key={i} src={staticFile(image)} style={{position: "absolute", top: 300, left: 0, width: 1080, height: 1180, opacity}} />;
      })}
      <div style={{position: "absolute", top: 1510, left: 60, right: 60, fontSize: 46, lineHeight: 1.35, textAlign: "center"}}>{caption}</div>
      <Audio src={staticFile(scene.audio)} />
    </AbsoluteFill>
  );
};

const Bundle: React.FC<Props> = ({scenes}) => {
  let from = 0;
  return (
    <AbsoluteFill>
      {scenes.map((scene) => {
        const start = from;
        from += scene.frames;
        return (
          <Sequence key={scene.id} from={start} durationInFrames={scene.frames}>
            <SceneView scene={scene} />
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};

// Tata letak dirancang pada 1080×1920; ukuran lain diperoleh lewat --scale.
registerRoot(() => (
  <Composition
    id="Bundle"
    component={Bundle}
    width={1080}
    height={1920}
    fps={25}
    durationInFrames={1}
    defaultProps={{title: "", width: 1080, height: 1920, fps: 25, scenes: []} as Props}
    calculateMetadata={({props}) => ({fps: props.fps, durationInFrames: Math.max(1, props.scenes.reduce((n, s) => n + s.frames, 0))})}
  />
));
