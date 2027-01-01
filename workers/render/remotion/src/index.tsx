import React from "react";
import {ThreeShot} from "./three/ThreeShot";
import {Caption} from "../../local/remotion/src/Caption";
import {AbsoluteFill, Audio, Composition, Freeze, Img, OffthreadVideo, Sequence, interpolate, registerRoot, staticFile, useCurrentFrame, useVideoConfig} from "remotion";
import {captionAt, chunkAt, pictureView} from "../../hyperframes/scene-state.js";

type Cue = {text: string; start: number; frames: number};
// Versi 2: shot terikat ke kata narasi. `start` dan `frames` dihitung dari awal adegan; `fade` dalam frame.
// Versi 3: shot berisi `clip` (sudah dinormalkan worker: H.264 tanpa suara, sesuai area gambar) dengan `clipFrames` frame, bukan `image`.
type Shot = {models?: string[]; modelCredit?: string; image?: string; clip?: string; clipFrames?: number; template?: string; params?: Record<string, unknown>; assets?: Record<string, string>; camera?: Record<string, unknown>; seed?: number; start: number; frames: number; transition: "cut" | "crossfade" | "dip"; fade: number; motion: "none" | "slow_push"; screenText?: string};
type Scene = {id: string; narration: string; screenText: string; images: string[]; shots?: Shot[]; audio: string; frames: number; cues?: Cue[]};
type Props = {title: string; width: number; height: number; fps: number; scenes: Scene[]};

const font = "DejaVu Sans, Noto Sans, sans-serif";

// Subtitle: pieces of at most 7 words, each lasting in proportion to its length.
// The cut and the progress are `chunkAt` in ../../hyperframes/scene-state.js, shared with the
// HyperFrames renderer so both draw the same caption at the same frame. With `cues` the pieces
// follow the sentence; without, they spread over the whole scene by text length.
// Klip dimulai bersama shot-nya, tanpa suara. Bila shot lebih panjang dari klip, frame terakhir ditahan.
const ClipPlayer: React.FC<{src: string; frames: number}> = ({src, frames}) => {
  const into = useCurrentFrame();
  return (
    <Freeze frame={Math.min(into, Math.max(0, frames - 1))}>
      <OffthreadVideo src={staticFile(src)} muted style={{width: "100%", height: "100%", objectFit: "cover"}} />
    </Freeze>
  );
};

// Gambar dan klip memenuhi layar; hanya template katalog 3D yang memakai kotak di antara judul dan subtitle.
// Gambar satu shot. `crossfade` memudar masuk di atas shot sebelumnya; `dip` diatur oleh lapisan hitam
// (lihat dipOpacity). `slow_push` membingkai gambar lewat `pictureView`, aturan yang juga dipakai HyperFrames.
const useTemplateBox = () => {
  const {width, height} = useVideoConfig();
  return width > height
    ? {top: height * 0.12, left: width * 0.15, width: width * 0.7, height: height * 0.7}
    : {top: 300, left: 0, width, height: 1180};
};

// Gambar SVG tampil utuh di atas salinan buramnya, sedikit di atas tengah supaya tidak tertutup subtitle.
const Picture: React.FC<{src: string; view: {scale: number; x: number; whole: boolean}}> = ({src, view}) => {
  const fill: React.CSSProperties = {position: "absolute", inset: 0, width: "100%", height: "100%"};
  return (
    <>
      {view.whole && <Img src={staticFile(src)} style={{...fill, objectFit: "cover", filter: "blur(40px) brightness(.55)", transform: "scale(1.15)"}} />}
      <Img src={staticFile(src)} style={{...fill, objectFit: view.whole ? "contain" : "cover", objectPosition: `${view.x}% ${view.whole ? 40 : 50}%`, transform: `scale(${view.scale})`}} />
    </>
  );
};

const ShotView: React.FC<{shot: Shot; cues?: Cue[]}> = ({shot, cues}) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const box = useTemplateBox();
  const picture = !shot.template || ["compose@1", "compose@2"].includes(shot.template)
    ? {top: 0, left: 0, width, height}
    : box;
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
        <Picture src={shot.image ?? ""} view={pictureView(shot, cues, frame, fps)} />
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
  const {width, height, fps} = useVideoConfig();
  const wide = width > height;
  const each = scene.frames / Math.max(1, scene.images.length);
  const shot = scene.shots?.find((s) => frame < s.start + s.frames) ?? scene.shots?.[scene.shots.length - 1];
  const screenText = shot?.screenText ?? scene.screenText;
  // Pictures and models fill the frame, so the headline is written over them, on a dark fade over a picture.
  // The dark outline keeps white titles readable over a bright picture (sky, paper), where the glow alone fades.
  const over = {zIndex: 1, textShadow: "0 0 14px #000, 0 2px 4px #000", WebkitTextStroke: "3px rgba(0,0,0,.6)", paintOrder: "stroke fill" as const};
  const cue = scene.cues?.find((c) => frame < c.start + c.frames) ?? scene.cues?.[scene.cues.length - 1];
  const text = cue?.text ?? scene.narration;
  const span = cue?.frames ?? scene.frames;
  const into = Math.max(0, Math.min(frame - (cue?.start ?? 0), span - 1));
  // Cut and progress come from the shared rule the HyperFrames page also draws with.
  const {caption, progress} = chunkAt(text, span, into);
  const captionWords = captionAt(caption, progress);
  return (
    <AbsoluteFill style={{backgroundColor: "#0b1020", color: "#e8ecf6", fontFamily: font}}>
      <div style={{position: "absolute", top: wide ? height * 0.025 : 150, left: 60, right: 60, fontSize: wide ? height * 0.04 : 40, fontWeight: 600, textAlign: "center", ...over}}>{screenText}</div>
      {scene.shots?.map((s, i) => <ShotView key={i} shot={s} cues={scene.cues} />)}
      {scene.shots ? <AbsoluteFill style={{backgroundColor: "#000", opacity: dipOpacity(frame, scene.shots)}} /> : null}
      {scene.images.map((image, i) => {
        const opacity = i === 0 ? 1 : interpolate(frame, [i * each - 8, i * each + 8], [0, 1], {extrapolateLeft: "clamp", extrapolateRight: "clamp"});
        return <AbsoluteFill key={i} style={{opacity, overflow: "hidden"}}><Picture src={image} view={pictureView({image, start: 0, frames: scene.frames, motion: "none"}, [], frame, fps)} /></AbsoluteFill>;
      })}
      {!shot?.template && <div style={{position: "absolute", inset: "0 0 auto", height: "22%", background: "linear-gradient(rgba(5,10,22,.84), rgba(5,10,22,.8) 55%, rgba(5,10,22,0))"}} />}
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
