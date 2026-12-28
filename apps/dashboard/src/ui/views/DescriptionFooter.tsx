/** Settings → Publishing → Description footer: what every new upload gets under its description. */
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useCallback, useId, useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { useT } from "../i18n";
import { Icon } from "../icons";
import { Failure, Loaded } from "../parts";
import { useUnsaved } from "../unsaved";
import { SectionCard } from "./SectionCard";

type Footer = Schemas["Footer"];
type Link = Schemas["FooterLink"];
type Draft = { text: string; channels: Schemas["ChannelAddress"][]; links: Link[] };

const draftOf = (footer: Footer): Draft => ({
  text: footer.text,
  channels: footer.channels.map(({ destination_id, label, url }) => ({ destination_id, label, url })),
  links: footer.links.map(({ label, url }) => ({ label, url })),
});

/** The same order and shape the server appends: the text, then one "name: address" per line. */
function preview(footer: Footer, draft: Draft): string {
  const named = footer.channels.map((channel, index) => ({
    label: draft.channels[index]?.label?.trim() || channel.destination_label,
    url: draft.channels[index]?.url?.trim() ?? "",
  }));
  const seen = new Set<string>();
  const lines = [...named, ...draft.links]
    .filter(({ url }) => url.trim() && !seen.has(url.trim()) && seen.add(url.trim()))
    .map(({ label, url }) => `${label.trim()}: ${url.trim()}`);
  return [draft.text.trim(), lines.join("\n")].filter(Boolean).join("\n\n");
}

type EditorProps = { footer: Footer; saved: boolean; onSaved: (version: number | null) => void };

function Editor({ footer, saved, onSaved }: EditorProps) {
  const t = useT();
  const id = useId();
  const [draft, setDraft] = useState<Draft>(() => draftOf(footer));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const dirty = JSON.stringify(draft) !== JSON.stringify(draftOf(footer));
  useUnsaved(dirty);
  const change = (next: Partial<Draft>) => setDraft((now) => ({ ...now, ...next }));
  const channel = (index: number, patch: Partial<Schemas["ChannelAddress"]>) =>
    change({ channels: draft.channels.map((c, i) => (i === index ? { ...c, ...patch } : c)) });
  const link = (index: number, patch: Partial<Link>) =>
    change({ links: draft.links.map((l, i) => (i === index ? { ...l, ...patch } : l)) });
  const move = (index: number, step: number) => {
    const links = [...draft.links];
    [links[index], links[index + step]] = [links[index + step], links[index]];
    change({ links });
  };

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      const next = await unwrap(
        api.PUT("/v1/owner/publishing-footer", {
          body: { expected_version: footer.version, ...draft },
        }),
      );
      onSaved(next.version);
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <div className="field">
        <label htmlFor={`${id}-text`}>{t("Teks (opsional)")}</label>
        <Textarea
          id={`${id}-text`}
          rows={3}
          maxLength={footer.limits.text_chars}
          value={draft.text}
          onChange={(e) => change({ text: e.target.value })}
        />
      </div>

      <fieldset className="m-0 grid gap-3 border-0 p-0">
        <legend className="mb-2 font-bold">{t("Kanal resmi")}</legend>
        {footer.channels.length === 0 && (
          <p className="empty">{t("Belum ada tujuan publikasi. Tambahkan di atas.")}</p>
        )}
        {footer.channels.map((item, index) => (
          <div key={item.destination_id} className="grid gap-2 md:grid-cols-[1fr_2fr]">
            <div className="field">
              <label htmlFor={`${id}-name-${index}`}>
                {t("Nama untuk {destination}", { destination: item.destination_label })}
              </label>
              <Input
                id={`${id}-name-${index}`}
                maxLength={footer.limits.label_chars}
                placeholder={item.destination_label}
                value={draft.channels[index]?.label ?? ""}
                onChange={(e) => channel(index, { label: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor={`${id}-url-${index}`}>
                {item.required
                  ? t("Alamat kanal {destination} (wajib)", { destination: item.destination_label })
                  : t("Alamat kanal {destination} (opsional)", { destination: item.destination_label })}
              </label>
              <Input
                id={`${id}-url-${index}`}
                type="url"
                inputMode="url"
                autoComplete="off"
                maxLength={footer.limits.url_chars}
                placeholder="https://"
                aria-invalid={item.required && !draft.channels[index]?.url?.trim()}
                value={draft.channels[index]?.url ?? ""}
                onChange={(e) => channel(index, { url: e.target.value })}
              />
            </div>
          </div>
        ))}
      </fieldset>

      <fieldset className="m-0 grid gap-3 border-0 p-0">
        <legend className="mb-2 font-bold">{t("Tautan lain")}</legend>
        {draft.links.length === 0 && <p className="empty">{t("Belum ada tautan lain.")}</p>}
        {draft.links.map((item, index) => (
          <div key={index} className="grid items-end gap-2 md:grid-cols-[1fr_2fr_auto]">
            <div className="field">
              <label htmlFor={`${id}-label-${index}`}>{t("Nama tautan {number}", { number: index + 1 })}</label>
              <Input
                id={`${id}-label-${index}`}
                required
                maxLength={footer.limits.label_chars}
                value={item.label}
                onChange={(e) => link(index, { label: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor={`${id}-link-${index}`}>{t("Alamat tautan {number}", { number: index + 1 })}</label>
              <Input
                id={`${id}-link-${index}`}
                type="url"
                required
                maxLength={footer.limits.url_chars}
                value={item.url}
                onChange={(e) => link(index, { url: e.target.value })}
              />
            </div>
            <div className="flex gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={index === 0}
                aria-label={t("Naikkan tautan {number}", { number: index + 1 })}
                onClick={() => move(index, -1)}
              >
                ↑
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={index === draft.links.length - 1}
                aria-label={t("Turunkan tautan {number}", { number: index + 1 })}
                onClick={() => move(index, 1)}
              >
                ↓
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={t("Hapus tautan {number}", { number: index + 1 })}
                onClick={() => change({ links: draft.links.filter((_, i) => i !== index) })}
              >
                <Icon name="trash" size={16} />
              </Button>
            </div>
          </div>
        ))}
        <div>
          <Button
            type="button"
            variant="outline"
            disabled={draft.links.length >= footer.limits.links}
            onClick={() => change({ links: [...draft.links, { label: "", url: "" }] })}
          >
            <Icon name="plus" size={16} /> {t("Tambah tautan")}
          </Button>
        </div>
      </fieldset>

      <div>
        <h3 className="mb-1">{t("Yang ditambahkan di bawah deskripsi")}</h3>
        <pre className="m-0 rounded-md border bg-muted p-3 text-sm break-words whitespace-pre-wrap">
          {preview(footer, draft) || t("Tidak ada tambahan.")}
        </pre>
        <p className="muted m-0 mt-1 text-sm">
          {t("Berlaku untuk penyerahan berikutnya. Video yang sudah diserahkan tidak berubah. Tautan di deskripsi Shorts tidak bisa diklik di YouTube.")}
        </p>
      </div>

      <div className="actions">
        <Button type="submit" disabled={busy || !dirty}>
          <Icon name="save" size={16} /> {t("Simpan footer")}
        </Button>
        <p className="m-0 font-bold" role="status">
          {busy ? t("Menyimpan…") : dirty ? t("Perubahan belum disimpan") : saved ? t("Tersimpan.") : ""}
        </p>
      </div>
      {error && <Failure error={error} />}
    </form>
  );
}

export function DescriptionFooter() {
  const t = useT();
  const footer = useResource(useCallback(() => unwrap(api.GET("/v1/owner/publishing-footer")), []), false);
  // Kept here: a save brings a new version, which starts a fresh editor.
  const [savedVersion, setSavedVersion] = useState<number | null>();
  return (
    <SectionCard
      icon="link"
      title={t("Footer deskripsi")}
      note={t("Ditambahkan otomatis pada setiap upload baru, untuk semua brand.")}
    >
      <Loaded resource={footer} what={t("footer")}>
        {(data) => (
          <Editor
            key={data.version ?? 0}
            footer={data}
            saved={savedVersion === data.version}
            onSaved={(version) => {
              setSavedVersion(version);
              footer.reload();
            }}
          />
        )}
      </Loaded>
    </SectionCard>
  );
}
