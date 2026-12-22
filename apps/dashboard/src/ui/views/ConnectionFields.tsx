import { useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Schemas } from "../../api/client";
import { Icon } from "../icons";
import { useT } from "../i18n";

/** One connection while it is edited. `models` is what the router listed in the last test. */
export type Connection = Schemas["RouteInput"] & { models?: string[] };

export const connectionBody = ({ base_url, model, api_key }: Connection) => ({
  base_url: base_url.trim(),
  model: model.trim(),
  api_key: api_key || undefined,
});

/** Address, key and model side by side, so it is clear which address a key belongs to. */
export function ConnectionFields({
  value,
  keySaved,
  urlLimit,
  keyLimit,
  modelPattern,
  onChange,
  onTest,
  children,
}: {
  value: Connection;
  /** The server holds a key for exactly this address. */
  keySaved: boolean;
  urlLimit: number;
  keyLimit: number;
  modelPattern: string;
  onChange: (patch: Partial<Connection>) => void;
  onTest: () => void;
  /** The other buttons of this connection, in the same row as its test. */
  children?: ReactNode;
}) {
  const t = useT();
  const id = useId();
  return (
    <>
      <div className="grid min-w-0 gap-3 lg:grid-cols-[3fr_2fr_3fr]">
        <div className="grid min-w-0 content-start gap-1.5">
          <label htmlFor={`${id}-url`} className="font-bold">{t("URL router")}</label>
          <Input
            id={`${id}-url`}
            type="url"
            inputMode="url"
            required
            autoComplete="off"
            spellCheck={false}
            maxLength={urlLimit}
            placeholder="https://…/v1"
            value={value.base_url}
            // A key belongs to one address: a new address starts without one.
            onChange={(e) => onChange({ base_url: e.target.value, api_key: undefined, models: undefined })}
          />
        </div>
        <div className="grid min-w-0 content-start gap-1.5">
          <label htmlFor={`${id}-key`} className="font-bold">{t("Kunci API untuk URL ini")}</label>
          <Input
            id={`${id}-key`}
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            required={!keySaved}
            maxLength={keyLimit}
            aria-describedby={`${id}-key-note`}
            placeholder={keySaved ? "••••••••" : undefined}
            value={value.api_key ?? ""}
            onChange={(e) => onChange({ api_key: e.target.value, models: undefined })}
          />
          <span id={`${id}-key-note`} className="muted text-sm">
            {keySaved
              ? t("Kunci tersimpan. Isi hanya untuk menggantinya.")
              : t("Isi kunci untuk URL ini. Setelah disimpan, nilainya tidak ditampilkan lagi.")}
          </span>
        </div>
        <div className="grid min-w-0 content-start gap-1.5">
          <label htmlFor={`${id}-model`} className="font-bold">{t("Model")}</label>
          <Input
            id={`${id}-model`}
            required
            autoComplete="off"
            spellCheck={false}
            // The server's pattern is anchored already, and so is the attribute.
            pattern={modelPattern.replace(/^\^|\$$/g, "")}
            list={`${id}-models`}
            value={value.model}
            onChange={(e) => onChange({ model: e.target.value })}
          />
          <datalist id={`${id}-models`}>
            {value.models?.map((model) => <option key={model} value={model} />)}
          </datalist>
          <span className="muted text-sm">
            {value.models
              ? t("{count} model tersedia. Ketik untuk mencari.", { count: value.models.length })
              : t("Tekan Uji koneksi untuk memuat daftar model.")}
          </span>
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" onClick={onTest}>
          <Icon name="link" size={16} /> {t("Uji koneksi")}
        </Button>
        {children}
      </div>
    </>
  );
}
