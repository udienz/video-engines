import { AbsoluteFill, Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLORS, FONT, frameState } from "../../shared/frame-state.js";
import { ThreeShot } from "./three/ThreeShot";
import { Caption } from "./Caption";

export const Main = ({ plan }: { plan: any }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = frameState(plan, frame);
  const { image, text } = plan.layout;
  if (s.three) {
    // 3D shot: full frame (text drawn over the picture on a bottom scrim) or inside the picture box.
    const full = s.three.area !== "image";
    const box = full ? { x: 0, y: 0, w: plan.width, h: plan.height } : image;
    const light = full;
    return (
      <AbsoluteFill style={{ background: COLORS.paper, fontFamily: FONT }}>
        <div style={{ position: "absolute", left: box.x, top: box.y, width: box.w, height: box.h, overflow: "hidden" }}>
          <ThreeShot shot={["compose@1", "compose@2"].includes(s.three.template) ? { ...s.three, ms: s.three.local * 1000 / fps, duration: s.three.frames * 1000 / fps } : s.three} width={box.w} height={box.h} />
        </div>
        {full && <div style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: text.h + 120, background: "linear-gradient(180deg, rgba(0,0,0,0) 0%, rgba(4,8,16,0.72) 45%, rgba(4,8,16,0.86) 100%)" }} />}
        <div style={{ position: "absolute", left: text.x, top: text.y, width: text.w, height: text.h, boxSizing: "border-box",
                      padding: "48px 64px", display: "flex", flexDirection: "column", justifyContent: "center", gap: 40, textAlign: "center" }}>
          <div style={{ fontSize: 60, fontWeight: 700, lineHeight: 1.15, color: light ? "#ffffff" : COLORS.ink, opacity: s.headlineOpacity }}>{s.headline}</div>
          <Caption words={s.captions} fontSize="clamp(32px, 4.5vw, 54px)" />
        </div>
      </AbsoluteFill>
    );
  }
  return (
    <AbsoluteFill style={{ background: COLORS.paper, fontFamily: FONT }}>
      <div style={{ position: "absolute", left: image.x, top: image.y, width: image.w, height: image.h, overflow: "hidden" }}>
        {s.images.map((img: any) => (
          <Img key={img.src} src={staticFile(`assets/${img.src}`)}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain",
                     opacity: img.opacity, transform: `scale(${s.zoom})` }} />
        ))}
      </div>
      <div style={{ position: "absolute", left: text.x, top: text.y, width: text.w, height: text.h, boxSizing: "border-box",
                    padding: "48px 64px", display: "flex", flexDirection: "column", justifyContent: "center", gap: 40, textAlign: "center" }}>
        <div style={{ fontSize: 60, fontWeight: 700, lineHeight: 1.15, color: COLORS.ink, opacity: s.headlineOpacity }}>{s.headline}</div>
        <Caption words={s.captions} fontSize="clamp(32px, 4.5vw, 54px)" />
      </div>
    </AbsoluteFill>
  );
};
