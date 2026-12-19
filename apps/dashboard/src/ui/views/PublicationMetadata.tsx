import { useCallback, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { reasonLabel } from "../labels";
import { translate } from "../i18n";
import { Loaded } from "../parts";

type View = Record<string, unknown>;
type Update = Schemas["MetadataUpdate"];

const FIELD_NAMES: Record<string, string> = {
  title: "Judul",
  description: "Deskripsi",
  tags: "Tag",
  category_id: "Kategori",
  license: "Lisensi",
  embeddable: "Boleh disematkan",
  public_stats_viewable: "Statistik publik",
  contains_synthetic_media: "Media sintetis",
};

const text = (value: unknown) => (typeof value === "string" ? value : "");
const flag = (value: unknown) => value === true;

/** The fields the owner changed, compared with what the platform shows now. */
function diff(form: FormData, current: View): Record<string, unknown> {
  const next: Record<string, unknown> = {
    title: String(form.get("title") ?? "").trim(),
    description: String(form.get("description") ?? ""),
    tags: String(form.get("tags") ?? "")
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean),
    category_id: String(form.get("category_id") ?? "").trim(),
    license: String(form.get("license") ?? ""),
    embeddable: form.get("embeddable") === "on",
    public_stats_viewable: form.get("public_stats_viewable") === "on",
    contains_synthetic_media: form.get("contains_synthetic_media") === "on",
  };
  const changes: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(next)) {
    if (JSON.stringify(value) !== JSON.stringify(current[name] ?? (name === "tags" ? [] : null))) {
      if (value !== "") changes[name] = value;
    }
  }
  return changes;
}

function History({ history }: { history: Update[] }) {
  if (history.length === 0) return <p className="muted">{translate("Belum ada perubahan metadata dari sini.")}</p>;
  return (
    <ul className="metadata-history">
      {history.map((update) => (
        <li key={update.id}>
          <strong>{Object.keys(update.changes).map((k) => translate(FIELD_NAMES[k] ?? k)).join(", ")}</strong>{" "}
          <span className={`badge ${update.state === "APPLIED" ? "good" : update.state === "FAILED" ? "bad" : "plain"}`}>
            {update.state === "APPLIED" ? translate("Berhasil") : update.state === "FAILED" ? translate("Gagal") : translate("Menunggu")}
          </span>
          <small className="block">
            {when(update.requested_at)}
            {update.error_code ? ` · ${reasonLabel(update.error_code)}` : ""}
          </small>
        </li>
      ))}
    </ul>
  );
}

/** Change the agreed fields of a video that is already published. Everything else stays as it is. */
export function PublicationMetadata({ publicationId }: { publicationId: string }) {
  const state = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/publications/{publication_id}/metadata", { params: { path: { publication_id: publicationId } } })),
      [publicationId],
    ),
    // No polling: every read is a call to YouTube that costs quota.
    false,
  );
  const ids = [useId(), useId(), useId(), useId(), useId(), useId()];
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  // The same changes keep one key, so pressing the button again after a lost answer is a replay.
  const key = useRef({ signature: "", value: "" });

  const submit = (current: View) => async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const changes = diff(form, current);
    if (Object.keys(changes).length === 0) {
      setMessage({ ok: false, text: translate("Tidak ada yang berubah.") });
      return;
    }
    const signature = JSON.stringify(changes);
    if (key.current.signature !== signature) key.current = { signature, value: crypto.randomUUID() };
    setBusy(true);
    setMessage(null);
    try {
      const done = await unwrap(
        api.POST("/v1/owner/publications/{publication_id}/metadata", {
          params: { path: { publication_id: publicationId } },
          body: {
            idempotency_key: key.current.value,
            reason: String(form.get("reason") ?? "").trim(),
            changes: changes as never,
          },
        }),
      );
      setMessage(
        done.state === "APPLIED"
          ? { ok: true, text: translate("Metadata di YouTube sudah diubah.") }
          : { ok: false, text: translate("YouTube menolak: {reason}", { reason: reasonLabel(done.error_code) }) },
      );
      if (done.state === "FAILED") key.current = { signature: "", value: "" };
      state.reload();
    } catch (error) {
      setMessage({ ok: false, text: error instanceof ApiError ? reasonLabel(error.code) : translate("Permintaan gagal") });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel" aria-labelledby="metadata-title">
      <h3 id="metadata-title">{translate("Metadata video yang sudah terbit")}</h3>
      <p className="muted">
        {translate("Hanya judul, deskripsi, tag, kategori, lisensi, dan tiga pengaturan status yang bisa diubah. Video, jadwal, privasi, bahasa, dan thumbnail tidak berubah.")}
      </p>
      <Loaded resource={state} what={translate("metadata")}>
        {({ current, current_error, history, remote_url }) => (
          <>
            {current_error && (
              <p className="failure" role="alert">
                {translate("YouTube tidak bisa dibaca: {reason}", { reason: reasonLabel(current_error) })}
              </p>
            )}
            {current && (
              <form onSubmit={submit(current)} key={JSON.stringify(current)}>
                <label htmlFor={ids[0]}>{translate("Judul")}</label>
                <Input id={ids[0]} name="title" defaultValue={text(current.title)} maxLength={100} required />
                <label htmlFor={ids[1]}>{translate("Deskripsi")}</label>
                <Textarea id={ids[1]} name="description" defaultValue={text(current.description)} maxLength={5000} rows={6} />
                <label htmlFor={ids[2]}>{translate("Tag (pisahkan dengan koma)")}</label>
                <Input id={ids[2]} name="tags" defaultValue={((current.tags as string[] | undefined) ?? []).join(", ")} />
                <label htmlFor={ids[3]}>{translate("Kategori (nomor)")}</label>
                <Input id={ids[3]} name="category_id" defaultValue={text(current.category_id)} inputMode="numeric" maxLength={3} />
                <label htmlFor={ids[4]}>{translate("Lisensi")}</label>
                <NativeSelect id={ids[4]} name="license" defaultValue={text(current.license) || "standard"}>
                  <option value="standard">{translate("Standar YouTube")}</option>
                  <option value="creative_commons">Creative Commons</option>
                </NativeSelect>
                <p>
                  <label>
                    <input type="checkbox" name="embeddable" defaultChecked={flag(current.embeddable)} /> {translate("Boleh disematkan")}
                  </label>
                  <br />
                  <label>
                    <input type="checkbox" name="public_stats_viewable" defaultChecked={flag(current.public_stats_viewable)} /> {translate("Statistik terlihat publik")}
                  </label>
                  <br />
                  <label>
                    <input type="checkbox" name="contains_synthetic_media" defaultChecked={flag(current.contains_synthetic_media)} /> {translate("Berisi media sintetis")}
                  </label>
                </p>
                <label htmlFor={ids[5]}>{translate("Alasan perubahan")}</label>
                <Input id={ids[5]} name="reason" maxLength={500} required />
                <p>
                  <Button type="submit" disabled={busy}>
                    {busy ? translate("Mengirim...") : translate("Ubah di YouTube")}
                  </Button>{" "}
                  {remote_url && (
                    <a href={remote_url} target="_blank" rel="noopener noreferrer">
                      {translate("Buka video")}
                    </a>
                  )}
                </p>
              </form>
            )}
            {message && (
              <p className={message.ok ? "muted" : "failure"} role={message.ok ? "status" : "alert"}>
                {message.text}
              </p>
            )}
            <h4>{translate("Riwayat perubahan")}</h4>
            <History history={history} />
          </>
        )}
      </Loaded>
    </section>
  );
}
