import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { useId, useState, type ReactNode } from "react";
import type { Edits } from "./publishPlan";

type Metadata = Record<string, unknown>;

const LANGUAGES = ["id", "en", "ms", "ar", "ja", "ko", "zh", "es", "fr", "de", "pt", "ru", "hi"];
/** A language tag as the platforms take it: "id", "en-US", "zh-Hant". */
const LANGUAGE_PATTERN = "[a-z]{2,3}(-[A-Za-z0-9]{2,8})*";
const LANGUAGE_HINT = "Kode bahasa, misalnya id atau en-US";
const hintId = (id: string) => `${id}-from`;

const YES_NO: Record<string, boolean | undefined> = { "": undefined, ya: true, tidak: false };
const flagText = (value: boolean | undefined) =>
  value === undefined ? "" : value ? "ya" : "tidak";
/** The editorial value in full, for a placeholder: the owner sees what is sent when the field stays empty. */
const sourceText = (value: unknown) =>
  value === undefined || value === null ? undefined : Array.isArray(value) ? value.join(", ") : String(value);
const said = (value: unknown) => {
  if (value === undefined || value === null) return "tidak disebut";
  if (typeof value === "boolean") return value ? "ya" : "tidak";
  const text = Array.isArray(value) ? value.join(", ") : String(value);
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
};

function Field({
  id,
  label,
  from,
  wide = false,
  children,
}: {
  id: string;
  label: string;
  from: unknown;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <div className={wide ? "field wide" : "field"}>
      <label htmlFor={id}>{label}</label>
      {children}
      <span id={hintId(id)} className="muted">
        Dari editorial: {said(from)}
      </span>
    </div>
  );
}

function Flag({
  label,
  field,
  edits,
  setEdits,
  metadata,
}: {
  label: string;
  field: "embeddable" | "public_stats_viewable" | "contains_synthetic_media";
  edits: Edits;
  setEdits: (next: Edits) => void;
  metadata: Metadata;
}) {
  const id = useId();
  return (
    <Field id={id} label={label} from={metadata[field]}>
      <NativeSelect
        id={id}
        aria-describedby={hintId(id)}
        value={flagText(edits[field])}
        onChange={(e) => setEdits({ ...edits, [field]: YES_NO[e.target.value] })}
      >
        <option value="">Ikuti editorial atau default tujuan</option>
        <option value="ya">Ya</option>
        <option value="tidak">Tidak</option>
      </NativeSelect>
    </Field>
  );
}

/**
 * What goes to the platform besides the video. The values come from the editorial handoff and
 * the destination's defaults without the owner doing anything; this form is only for editing.
 */
export function PublishFields({
  metadata,
  hasThumbnail,
  edits,
  setEdits,
  publishAt,
  setPublishAt,
}: {
  metadata: Metadata;
  hasThumbnail: boolean;
  edits: Edits;
  setEdits: (next: Edits) => void;
  publishAt: string;
  setPublishAt: (value: string) => void;
}) {
  const ids = { description: useId(), tags: useId(), language: useId(), audio: useId() };
  const languages = useId();
  const license = useId();
  const schedule = useId();
  const [tagText, setTagText] = useState("");
  return (
    <details className="publish-fields">
      <summary>Metadata untuk platform dan jadwal tayang</summary>
      <p className="muted">
        Terisi sendiri dari editorial dan default tujuan. Ubah hanya yang ingin Anda ganti; yang
        tidak diubah tetap seperti sumbernya. Thumbnail:{" "}
        {hasThumbnail ? "ada di handoff." : "tidak ada di handoff, jadi tidak dikirim."}
      </p>
      <datalist id={languages}>
        {LANGUAGES.map((code) => (
          <option key={code} value={code} />
        ))}
      </datalist>
      <div className="fields">
        <Field id={ids.description} label="Deskripsi" from={metadata.description} wide>
          <Textarea
            id={ids.description}
            name="description"
            aria-describedby={hintId(ids.description)}
            rows={4}
            maxLength={5000}
            placeholder={sourceText(metadata.description)}
            value={edits.description ?? ""}
            onChange={(e) =>
              setEdits({ ...edits, description: e.target.value === "" ? undefined : e.target.value })
            }
          />
        </Field>
        <Field id={ids.tags} label="Tag (pisahkan dengan koma)" from={metadata.tags} wide>
          <Input
            id={ids.tags}
            name="tags"
            autoComplete="off"
            spellCheck={false}
            aria-describedby={hintId(ids.tags)}
            placeholder={sourceText(metadata.tags)}
            value={tagText}
            onChange={(e) => {
              setTagText(e.target.value);
              const tags = e.target.value
                .split(",")
                .map((tag) => tag.trim())
                .filter(Boolean);
              setEdits({ ...edits, tags: tags.length > 0 ? [...new Set(tags)] : undefined });
            }}
          />
        </Field>
        <Field id={ids.language} label="Bahasa judul dan deskripsi" from={metadata.language}>
          <Input
            id={ids.language}
            name="language"
            autoComplete="off"
            spellCheck={false}
            list={languages}
            pattern={LANGUAGE_PATTERN}
            title={LANGUAGE_HINT}
            aria-describedby={hintId(ids.language)}
            value={edits.language ?? ""}
            onChange={(e) => setEdits({ ...edits, language: e.target.value.trim() || undefined })}
          />
        </Field>
        <Field id={ids.audio} label="Bahasa audio" from={metadata.audio_language}>
          <Input
            id={ids.audio}
            name="audio_language"
            autoComplete="off"
            spellCheck={false}
            list={languages}
            pattern={LANGUAGE_PATTERN}
            title={LANGUAGE_HINT}
            aria-describedby={hintId(ids.audio)}
            value={edits.audio_language ?? ""}
            onChange={(e) =>
              setEdits({ ...edits, audio_language: e.target.value.trim() || undefined })
            }
          />
        </Field>
        <Field id={license} label="Lisensi" from={metadata.license}>
          <NativeSelect
            id={license}
            aria-describedby={hintId(license)}
            value={edits.license ?? ""}
            onChange={(e) =>
              setEdits({ ...edits, license: (e.target.value || undefined) as Edits["license"] })
            }
          >
            <option value="">Ikuti editorial atau default tujuan</option>
            <option value="standard">Standar platform</option>
            <option value="creative_commons">Creative Commons</option>
          </NativeSelect>
        </Field>
        <Flag label="Boleh di-embed" field="embeddable" {...{ edits, setEdits, metadata }} />
        <Flag
          label="Statistik publik terlihat"
          field="public_stats_viewable"
          {...{ edits, setEdits, metadata }}
        />
        <Flag
          label="Memuat media sintetis (AI)"
          field="contains_synthetic_media"
          {...{ edits, setEdits, metadata }}
        />
        <div className="field">
          <label htmlFor={schedule}>Jadwal tayang (zona waktu browser ini)</label>
          <Input
            id={schedule}
            name="publish_at"
            autoComplete="off"
            type="datetime-local"
            value={publishAt}
            onChange={(e) => setPublishAt(e.target.value)}
          />
          <span className="muted">
            Kosong: tayang segera setelah diunggah. Diisi: diunggah sebagai privat, lalu YouTube
            menayangkannya pada waktu itu, paling cepat 15 menit dari sekarang.
          </span>
        </div>
      </div>
    </details>
  );
}
