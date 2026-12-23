import { useId } from "react";
import { Box, Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { translate } from "../i18n";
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

export function VisualStyles({
  styles,
  selected,
  onChange,
}: {
  styles: Record<string, string>;
  /** Controlled selection; omitted, the first style (``auto``) is chosen. */
  selected?: string;
  onChange?: (value: string) => void;
}) {
  const id = useId();
  return (
    <fieldset className="style-library">
      <legend>{translate("Gaya visual")}</legend>
      <p className="muted">{translate("Pilih gaya lalu periksa produksi. Cuplikan berasal dari uji pengembangan.")}</p>
      <div className="style-grid">
        {Object.entries(styles).map(([style, rawTitle]) => {
          const unavailable = /belum tersedia/i.test(rawTitle);
          const title = translate(rawTitle.replace(/\s*\((?:belum )?tersedia\)\s*/i, "").trim());
          const sample = samples[style];
          const hint = style === "auto" ? translate("Ikuti brief dan preset.") :
            style === "full-3d" ? translate("Visual sains dibuat dari template 3D prosedural.") : sample && translate(sample.title);
          return (
            <div key={style} className="style-card">
              <label className="visual-option">
                {sample ? (
                  <img src={`/styles/${sample.file}.jpg`} alt="" width="360" height="245" />
                ) : style === "auto" ? (
                  <span className="style-symbol style-symbol-text" aria-hidden="true">
                    {translate("Auto")}
                  </span>
                ) : (
                  <span className="style-symbol"><Box aria-hidden="true" size={36} /></span>
                )}
                <span className="style-choice">
                  <input type="radio" name="style" value={style}
                    {...(onChange
                      ? { checked: (selected ?? "auto") === style }
                      : { defaultChecked: style === "auto" })}
                    onChange={onChange ? () => onChange(style) : undefined}
                    aria-describedby={hint ? `${id}-${style}` : undefined} />
                  <span>
                    {title}
                    {unavailable && (
                      <small className="block muted">{translate("belum tersedia")}</small>
                    )}
                  </span>
                </span>
              </label>
              {hint && <span id={`${id}-${style}`} className="muted">{hint}</span>}
              {sample && (
                <Sheet>
                  <SheetTrigger asChild>
                    <Button type="button" variant="outline" aria-label={translate("Putar cuplikan {title}", { title: translate(sample.title) })}>
                      <Play aria-hidden="true" /> {translate("Putar cuplikan")}
                    </Button>
                  </SheetTrigger>
                  <SheetContent className="overflow-y-auto">
                    <SheetHeader>
                      <SheetTitle>{translate(sample.title)}</SheetTitle>
                      <SheetDescription>{translate(sample.detail)} {translate("Cuplikan tanpa suara.")}</SheetDescription>
                    </SheetHeader>
                    <video className="style-sample" aria-label={translate(sample.title)} src={`/styles/${sample.file}.mp4`}
                      controls muted playsInline autoPlay={!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches} />
                    <details className="px-4 pb-4">
                      <summary>{translate("Detail teknis")}</summary>
                      <p>{translate(sample.renderer)} · 360 × 640 · 24 fps</p>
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
