import { useId, useState } from "react";

import type { Edits } from "./publishPlan";

type Metadata = Record<string, unknown>;

const YES_NO: Record<string, boolean | undefined> = { "": undefined, ya: true, tidak: false };
const flagText = (value: boolean | undefined) =>
  value === undefined ? "" : value ? "ya" : "tidak";
const said = (value: unknown) =>
  value === undefined || value === null
    ? "tidak disebut"
    : typeof value === "boolean"
      ? value
        ? "ya"
        : "tidak"
      : Array.isArray(value)
        ? value.join(", ")
        : String(value);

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
    <>
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        value={flagText(edits[field])}
        onChange={(e) => setEdits({ ...edits, [field]: YES_NO[e.target.value] })}
      >
        <option value="">Ikuti editorial atau default tujuan</option>
        <option value="ya">Ya</option>
        <option value="tidak">Tidak</option>
      </select>
      <span className="muted">Editorial: {said(metadata[field])}</span>
    </>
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
      <label htmlFor={ids.description}>Deskripsi</label>
      <textarea
        id={ids.description}
        rows={4}
        maxLength={5000}
        placeholder={said(metadata.description)}
        value={edits.description ?? ""}
        onChange={(e) =>
          setEdits({ ...edits, description: e.target.value === "" ? undefined : e.target.value })
        }
      />
      <label htmlFor={ids.tags}>Tag (pisahkan dengan koma)</label>
      <input
        id={ids.tags}
        placeholder={said(metadata.tags)}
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
      <label htmlFor={ids.language}>Bahasa judul dan deskripsi</label>
      <input
        id={ids.language}
        placeholder={said(metadata.language)}
        value={edits.language ?? ""}
        onChange={(e) => setEdits({ ...edits, language: e.target.value.trim() || undefined })}
      />
      <label htmlFor={ids.audio}>Bahasa audio</label>
      <input
        id={ids.audio}
        placeholder={said(metadata.audio_language)}
        value={edits.audio_language ?? ""}
        onChange={(e) => setEdits({ ...edits, audio_language: e.target.value.trim() || undefined })}
      />
      <label htmlFor={license}>Lisensi</label>
      <select
        id={license}
        value={edits.license ?? ""}
        onChange={(e) =>
          setEdits({ ...edits, license: (e.target.value || undefined) as Edits["license"] })
        }
      >
        <option value="">Ikuti editorial atau default tujuan</option>
        <option value="standard">Standar platform</option>
        <option value="creative_commons">Creative Commons</option>
      </select>
      <span className="muted">Editorial: {said(metadata.license)}</span>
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
      <label htmlFor={schedule}>Jadwal tayang (zona waktu browser ini)</label>
      <input
        id={schedule}
        type="datetime-local"
        value={publishAt}
        onChange={(e) => setPublishAt(e.target.value)}
      />
      <p className="muted">
        Kosong: video tayang segera setelah diunggah. Diisi: video diunggah sebagai privat dan
        YouTube menayangkannya pada waktu itu. Paling cepat 15 menit dari sekarang.
      </p>
    </details>
  );
}
