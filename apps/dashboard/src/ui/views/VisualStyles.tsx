import { useId } from "react";
import { Box, Play, WandSparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";

const samples: Record<string, { file: string; title: string; detail: string; renderer: string }> = {
  "cartoon-2d": {
    file: "toba",
    title: "Legenda Danau Toba",
    detail: "Ekspresi Toba berubah saat ia memarahi Samosir.",
    renderer: "Remotion dengan ilustrasi SVG berlapis",
  },
  "cartoon-2.5d": {
    file: "sawah",
    title: "Timun Mas",
    detail: "Karakter datar bergerak melintasi sawah dan hutan tiga dimensi.",
    renderer: "Remotion dan Three.js",
  },
};

export function VisualStyles({ styles }: { styles: Record<string, string> }) {
  const id = useId();
  return (
    <fieldset className="style-library">
      <legend>Gaya visual</legend>
      <p className="muted">Pilih gaya lalu periksa produksi. Cuplikan berasal dari uji pengembangan.</p>
      <div className="style-grid">
        {Object.entries(styles).map(([value, title]) => {
          const sample = samples[value];
          const Icon = value === "auto" ? WandSparkles : Box;
          const hint = value === "auto" ? "Ikuti brief dan preset." :
            value === "full-3d" ? "Visual sains dibuat dari template 3D prosedural." : sample?.title;
          return (
            <div key={value} className="style-card">
              <label className="visual-option">
                {sample ? <img src={`/styles/${sample.file}.jpg`} alt="" width="360" height="245" /> :
                  <span className="style-symbol"><Icon aria-hidden="true" size={36} /></span>}
                <span className="style-choice">
                  <input type="radio" name="style" value={value} defaultChecked={value === "auto"}
                    aria-describedby={hint ? `${id}-${value}` : undefined} />
                  <span>{title}</span>
                </span>
              </label>
              {hint && <span id={`${id}-${value}`} className="muted">{hint}</span>}
              {sample && (
                <Sheet>
                  <SheetTrigger asChild>
                    <Button type="button" variant="outline" aria-label={`Putar cuplikan ${sample.title}`}>
                      <Play aria-hidden="true" /> Putar cuplikan
                    </Button>
                  </SheetTrigger>
                  <SheetContent className="overflow-y-auto">
                    <SheetHeader>
                      <SheetTitle>{sample.title}</SheetTitle>
                      <SheetDescription>{sample.detail} Cuplikan tanpa suara.</SheetDescription>
                    </SheetHeader>
                    <video className="style-sample" aria-label={sample.title} src={`/styles/${sample.file}.mp4`}
                      controls muted playsInline autoPlay={!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches} />
                    <details className="px-4 pb-4">
                      <summary>Detail teknis</summary>
                      <p>{sample.renderer} · 360 × 640 · 24 fps</p>
                    </details>
                  </SheetContent>
                </Sheet>
              )}
            </div>
          );
        })}
      </div>
    </fieldset>
  );
}
