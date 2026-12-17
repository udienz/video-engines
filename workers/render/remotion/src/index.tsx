import React from "react";
import {ThreeShot} from "./three/ThreeShot";
import {Caption} from "../../local/remotion/src/Caption";
import {AbsoluteFill, Audio, Composition, Freeze, Img, OffthreadVideo, Sequence, interpolate, registerRoot, staticFile, useCurrentFrame, useVideoConfig} from "remotion";
import {captionAt} from "../../hyperframes/scene-state.js";

type Cue = {text: string; start: number; frames: number};
// Versi 2: shot terikat ke kata narasi. `start` dan `frames` dihitung dari awal adegan; `fade` dalam frame.
// Versi 3: shot berisi `clip` (sudah dinormalkan worker: H.264 tanpa suara, sesuai area gambar) dengan `clipFrames` frame, bukan `image`.
type Shot = {models?: string[]; modelCredit?: string; image?: string; clip?: string; clipFrames?: number; template?: string; params?: Record<string, unknown>; assets?: Record<string, string>; camera?: Record<string, unknown>; seed?: number; start: number; frames: number; transition: "cut" | "crossfade" | "dip"; fade: number; motion: "none" | "slow_push"; screenText?: string};
type Scene = {id: string; narration: string; screenText: string; images: string[]; shots?: Shot[]; audio: string; frames: number; cues?: Cue[]};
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

// Klip dimulai bersama shot-nya, tanpa suara. Bila shot lebih panjang dari klip, frame terakhir ditahan.
const ClipPlayer: React.FC<{src: string; frames: number}> = ({src, frames}) => {
  const into = useCurrentFrame();
  return (
    <Freeze frame={Math.min(into, Math.max(0, frames - 1))}>
      <OffthreadVideo src={staticFile(src)} muted style={{width: "100%", height: "100%", objectFit: "cover"}} />
    </Freeze>
  );
};

// Gambar satu shot. `crossfade` memudar masuk di atas shot sebelumnya; `dip` diatur oleh lapisan hitam
// (lihat dipOpacity). `slow_push` memperbesar pelan selama shot.
const usePicture = () => {
  const {width, height} = useVideoConfig();
  return width > height
    ? {top: height * 0.12, left: width * 0.15, width: width * 0.7, height: height * 0.7}
    : {top: 300, left: 0, width, height: 1180};
};

const ShotView: React.FC<{shot: Shot; cues?: Cue[]}> = ({shot, cues}) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const standardPicture = usePicture();
  const picture = ["compose@1", "compose@2"].includes(shot.template ?? "")
    ? {top: 0, left: 0, width, height}
    : standardPicture;
  if (frame < shot.start) return null;
  const into = frame - shot.start;
  const opacity = shot.transition === "crossfade" && shot.fade > 0 ? interpolate(into, [0, shot.fade], [0, 1], {extrapolateRight: "clamp"}) : 1;
  const scale = shot.motion === "slow_push" ? interpolate(into, [0, shot.frames], [1, 1.06], {extrapolateRight: "clamp"}) : 1;
  return (
    <div style={{position: "absolute", ...picture, overflow: "hidden", opacity}}>
      {shot.template ? (
        <div style={{width: "100%", height: "100%", transform: `scale(${scale})`}}>
          <Sequence from={shot.start} durationInFrames={shot.frames}>
            <ThreeShot shot={{template: shot.template, models: shot.models, params: shot.params, assets: shot.assets, camera: shot.camera, seed: shot.seed, ms: into * 1000 / fps, duration: shot.frames * 1000 / fps,
              cues: cues?.filter((c) => c.start < shot.start + shot.frames && c.start + c.frames > shot.start)
                .map((c) => ({start: Math.max(0, c.start - shot.start) * 1000 / fps,
                  end: Math.min(shot.frames, c.start + c.frames - shot.start) * 1000 / fps})),
              progress: Math.max(0, Math.min(1, into / Math.max(1, shot.frames - 1)))}} width={picture.width} height={picture.height} />
            {shot.modelCredit && (
              <div style={{position: "absolute", bottom: 20, right: 20, padding: "6px 12px",
                borderRadius: 4, color: "white", backgroundColor: "#0b1220", fontSize: 25}}>
                {shot.modelCredit}
              </div>
            )}
          </Sequence>
        </div>
      ) : shot.clip ? (
        <div style={{width: "100%", height: "100%", transform: `scale(${scale})`}}>
          <Sequence from={shot.start}>
            <ClipPlayer src={shot.clip} frames={shot.clipFrames ?? 1} />
          </Sequence>
        </div>
      ) : (
        <Img src={staticFile(shot.image ?? "")} style={{width: "100%", height: "100%", objectFit: "cover", transform: `scale(${scale})`}} />
      )}
    </div>
  );
};

// Lapisan hitam untuk transisi `dip`. Di awal adegan hanya memudar keluar (adegan tidak saling tumpang);
// di dalam adegan hitam penuh tepat saat pergantian shot.
const dipOpacity = (frame: number, shots: Shot[]) =>
  shots.reduce((most, shot, i) => {
    if (shot.transition !== "dip" || shot.fade <= 0) return most;
    const o = i === 0 ? interpolate(frame, [0, shot.fade], [1, 0], {extrapolateRight: "clamp"}) : interpolate(frame, [shot.start - shot.fade / 2, shot.start, shot.start + shot.fade / 2], [0, 1, 0], {extrapolateLeft: "clamp", extrapolateRight: "clamp"});
    return Math.max(most, o);
  }, 0);

const SceneView: React.FC<{scene: Scene}> = ({scene}) => {
  const frame = useCurrentFrame();
  const picture = usePicture();
  const {width, height} = useVideoConfig();
  const wide = width > height;
  const each = scene.frames / Math.max(1, scene.images.length);
  const shot = scene.shots?.find((s) => frame < s.start + s.frames) ?? scene.shots?.[scene.shots.length - 1];
  const screenText = shot?.screenText ?? scene.screenText;
  const cue = scene.cues?.find((c) => frame < c.start + c.frames) ?? scene.cues?.[scene.cues.length - 1];
  const text = cue?.text ?? scene.narration;
  const parts = chunks(text);
  const span = cue?.frames ?? scene.frames;
  const into = Math.max(0, Math.min(frame - (cue?.start ?? 0), span - 1));
  const at = (into / span) * text.length;
  let chunkStart = 0;
  let caption = parts[parts.length - 1];
  for (const part of parts) {
    if (chunkStart + part.length + 1 > at) { caption = part; break; }
    chunkStart += part.length + 1;
  }
  const captionWords = captionAt(caption, (at - chunkStart) / Math.max(1, caption.length));
  return (
    <AbsoluteFill style={{backgroundColor: "#0b1020", color: "#e8ecf6", fontFamily: font}}>
      <div style={{position: "absolute", top: wide ? height * 0.025 : 150, left: 60, right: 60, fontSize: wide ? height * 0.04 : 40, textAlign: "center"}}>{screenText}</div>
      {scene.shots?.map((s, i) => <ShotView key={i} shot={s} cues={scene.cues} />)}
      {scene.shots ? <AbsoluteFill style={{backgroundColor: "#000", opacity: dipOpacity(frame, scene.shots)}} /> : null}
      {scene.images.map((image, i) => {
        const opacity = i === 0 ? 1 : interpolate(frame, [i * each - 8, i * each + 8], [0, 1], {extrapolateLeft: "clamp", extrapolateRight: "clamp"});
        return <Img key={i} src={staticFile(image)} style={{position: "absolute", ...picture, opacity}} />;
      })}
      <div style={{position: "absolute", top: wide ? height * 0.84 : height * 0.78, left: "6%", right: "6%", textAlign: "center"}}>
        <Caption words={captionWords} fontSize={wide ? height * 0.043 : 46} />
      </div>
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

registerRoot(() => (
  <Composition
    id="Bundle"
    component={Bundle}
    width={1080}
    height={1920}
    fps={25}
    durationInFrames={1}
    defaultProps={{title: "", width: 1080, height: 1920, fps: 25, scenes: []} as Props}
    calculateMetadata={({props}) => ({width: props.width, height: props.height, fps: props.fps, durationInFrames: Math.max(1, props.scenes.reduce((n, s) => n + s.frames, 0))})}
  />
));
