import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { useCallback, useId, useState, type ReactNode } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { wib } from "../format";
import type { Edits } from "./publishPlan";
import { CATEGORIES, MAX_TAG_CHARS, playlistId, tagLength } from "./youtubeChoices";

type Metadata = Record<string, unknown>;

const hintId = (id: string) => `${id}-from`;

const YES_NO: Record<string, boolean | undefined> = { "": undefined, ya: true, tidak: false };
const flagText = (value: boolean | undefined) =>
  value === undefined ? "" : value ? "ya" : "tidak";
/** The editorial value in full, for a placeholder: the owner sees what is sent when the field stays empty. */
const sourceText = (value: unknown) =>
  value === undefined || value === null ? undefined : Array.isArray(value) ? value.join(", ") : String(value);
const said = (value: unknown) => {
  if (value === undefined || value === null) return translate("tidak disebut");
  if (typeof value === "boolean") return value ? translate("ya") : translate("tidak");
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
        {translate("Dari editorial: {value}", { value: said(from) })}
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
  field: "embeddable" | "public_stats_viewable" | "contains_synthetic_media" | "notify_subscribers" | "thumbnail";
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
        <option value="">{translate("Ikuti editorial atau default tujuan")}</option>
        <option value="ya">{translate("Ya")}</option>
        <option value="tidak">{translate("Tidak")}</option>
      </NativeSelect>
    </Field>
  );
}

/**
 * What goes to the platform besides the video. The values come from the editorial handoff and
 * the destination's defaults without the owner doing anything; this form is only for editing.
 */
export function PublishFields({
  platforms,
  metadata,
  hasThumbnail,
  edits,
  setEdits,
  publishAt,
  setPublishAt,
}: {
  /** Where it goes. Empty while not known, which shows the YouTube fields. */
  platforms: string[];
  metadata: Metadata;
  hasThumbnail: boolean;
  edits: Edits;
  setEdits: (next: Edits) => void;
  publishAt: string;
  setPublishAt: (value: string) => void;
}) {
  const ids = { description: useId(), tags: useId(), category: useId(), playlist: useId() };
  const license = useId();
  const schedule = useId();
  const [tagText, setTagText] = useState("");
  const [cover, setCover] = useState("");
  const coverId = useId();
  const youtube = !platforms.length || platforms.includes("youtube");
  const reel = platforms.includes("instagram");
  const tiktok = platforms.includes("tiktok");
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const limits = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []),
    false,
  );
  return (
    <details className="publish-fields">
      <summary>{translate("Metadata untuk platform dan jadwal tayang")}</summary>
      <p className="muted">
        {translate("Terisi sendiri dari editorial dan default tujuan. Ubah hanya yang ingin Anda ganti; yang tidak diubah tetap seperti sumbernya.")}
        {youtube && (
          <>
            {" "}
            {translate("Thumbnail:")}{" "}
            {hasThumbnail ? translate("ada di handoff.") : translate("tidak ada di handoff, jadi tidak dikirim.")}
          </>
        )}
      </p>
      <p>
        <label>{translate("Bahasa:")}</label> <span translate="no">{said(metadata.language)}</span>, {translate("bahasa audio:")}{" "}
        <span translate="no">{said(metadata.audio_language)}</span>. {translate("Bahasa ikut identitas video dari editorial dan tidak diubah di sini.")}
      </p>
      <div className="fields">
        <Field id={ids.description} label={translate("Deskripsi")} from={metadata.description} wide>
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
        <Field id={ids.tags} label={translate("Tag (pisahkan dengan koma)")} from={metadata.tags} wide>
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
          <span className="muted" role="status">
            {translate("{used} dari {max} karakter", {
              used: tagLength(edits.tags ?? (metadata.tags as string[] | undefined) ?? []),
              max: MAX_TAG_CHARS,
            })}
          </span>
        </Field>
        {youtube && (
          <>
            <Field id={ids.category} label={translate("Kategori")} from={metadata.category_id}>
              <NativeSelect
                id={ids.category}
                aria-describedby={hintId(ids.category)}
                value={edits.category_id ?? ""}
                onChange={(e) => setEdits({ ...edits, category_id: e.target.value || undefined })}
              >
                <option value="">{translate("Ikuti editorial atau default tujuan")}</option>
                {CATEGORIES.map(([value, label]) => (
                  <option key={value} value={value}>
                    {translate(label)}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field id={ids.playlist} label={translate("Playlist (ID atau tautan)")} from={metadata.playlist_id}>
              <Input
                id={ids.playlist}
                name="playlist_id"
                autoComplete="off"
                spellCheck={false}
                aria-describedby={hintId(ids.playlist)}
                placeholder={sourceText(metadata.playlist_id)}
                value={edits.playlist_id ?? ""}
                onChange={(e) => setEdits({ ...edits, playlist_id: playlistId(e.target.value) || undefined })}
              />
            </Field>
            <Flag label={translate("Beri tahu pelanggan")} field="notify_subscribers" {...{ edits, setEdits, metadata }} />
            <Flag label={translate("Pasang thumbnail")} field="thumbnail" {...{ edits, setEdits, metadata }} />
            <Field id={license} label={translate("Lisensi")} from={metadata.license}>
              <NativeSelect
                id={license}
                aria-describedby={hintId(license)}
                value={edits.license ?? ""}
                onChange={(e) =>
                  setEdits({ ...edits, license: (e.target.value || undefined) as Edits["license"] })
                }
              >
                <option value="">{translate("Ikuti editorial atau default tujuan")}</option>
                <option value="standard">{translate("Standar platform")}</option>
                <option value="creative_commons">Creative Commons</option>
              </NativeSelect>
            </Field>
            <Flag label={translate("Boleh di-embed")} field="embeddable" {...{ edits, setEdits, metadata }} />
            <Flag
              label={translate("Statistik publik terlihat")}
              field="public_stats_viewable"
              {...{ edits, setEdits, metadata }}
            />
          </>
        )}
        <Flag
          label={translate("Memuat media sintetis (AI)")}
          field="contains_synthetic_media"
          {...{ edits, setEdits, metadata }}
        />
        {reel && (
          <div className="field">
            <label htmlFor={coverId}>{translate("Frame sampul Reel (milidetik dari awal)")}</label>
            <Input
              id={coverId}
              name="thumb_offset_ms"
              type="number"
              inputMode="numeric"
              step={1}
              min={limits.data?.thumb_offset_min_ms}
              max={limits.data?.thumb_offset_max_ms}
              value={cover}
              onChange={(e) => {
                setCover(e.target.value);
                setEdits({ ...edits, thumb_offset_ms: e.target.value === "" ? undefined : Number(e.target.value) });
              }}
            />
            <span className="muted">{translate("Kosong: ikuti default tujuan.")}</span>
          </div>
        )}
        <div className="field">
          <label htmlFor={schedule}>{translate("Jadwal tayang (zona waktu browser ini)")}</label>
          <Input
            id={schedule}
            name="publish_at"
            autoComplete="off"
            type="datetime-local"
            value={publishAt}
            onChange={(e) => setPublishAt(e.target.value)}
          />
          <span className="muted">
            {translate("Zona waktu browser: {zone}.", { zone })}
          </span>
          <span className="muted">
            {youtube &&
              translate("Kosong: tayang segera setelah diunggah. Diisi: diunggah sebagai privat, lalu YouTube menayangkannya pada waktu itu, paling cepat 15 menit dari sekarang.")}
            {reel && ` ${translate("Instagram tidak punya jadwal sendiri: sistem ini menahan unggahan lalu menerbitkannya pada waktu itu.")}`}
            {tiktok && ` ${translate("TikTok tidak menerima jadwal dari API: sistem ini menahan unggahan lalu mengirimkannya pada waktu itu.")}`}
          </span>
          {tiktok && (
            <span className="muted">
              {translate("TikTok memakai koneksi Zernio; tidak ada formulir secret native di sini.")}
            </span>
          )}
          {publishAt && (
            <span className="muted" role="status">
              {translate("Setara {time}; dikirim ke API sebagai waktu UTC.", {
                time: wib(new Date(publishAt).toISOString()),
              })}
            </span>
          )}
        </div>
      </div>
    </details>
  );
}
