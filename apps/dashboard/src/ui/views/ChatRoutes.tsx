import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useKeepFocus, type Resource } from "../hooks";
import { useT } from "../i18n";
import { Loaded } from "../parts";
import { UnsavedNote, type Draft } from "../unsaved";
import { ConnectionFields, connectionBody, type Connection as Row } from "./ConnectionFields";

const path = "/v1/owner/chat-routes";

type Stored = Schemas["RouteInput"][];

const sameRoutes = (rows: Stored, stored: Stored) =>
  rows.length === stored.length &&
  rows.every((row, i) => row.base_url === stored[i].base_url && row.model === stored[i].model && !row.api_key);

export function ChatRoutes({
  settings,
  draft,
  onDraft,
}: {
  settings: Resource<Schemas["ChatSettings"]>;
  draft: Draft<Stored> | undefined;
  onDraft: (draft: Draft<Stored> | undefined) => void;
}) {
  const t = useT();
  // What each router listed in its last test, by address.
  const [models, setModels] = useState<Record<string, string[] | undefined>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [tested, setTested] = useState<{ row: number; ok?: boolean; text: string }>();
  const { keep: keepFocus, fallback: noticeRef } = useKeepFocus<HTMLParagraphElement>(busy);
  const rows: Row[] = (draft?.value ?? settings.data?.routes ?? []).map((row) => ({ ...row, models: models[row.base_url] }));
  const dirty = Boolean(draft && !draft.saved);
  function clear() {
    setError(undefined);
    setNotice(undefined);
    setTested(undefined);
  }
  function edit(next: Row[]) {
    clear();
    const value = next.map(({ base_url, model, api_key }) => ({ base_url, model, api_key }));
    onDraft(sameRoutes(value, settings.data?.routes ?? []) ? undefined : { value });
  }
  function update(i: number, patch: Partial<Row>) {
    if ("models" in patch) setModels((old) => ({ ...old, [rows[i].base_url]: patch.models }));
    edit(rows.map((row, index) => index === i ? { ...row, ...patch } : row));
  }
  function discard() {
    clear();
    setModels({});
    onDraft(undefined);
    setNotice(t("Perubahan dibuang."));
    // The button that had the focus is gone afterwards.
    noticeRef.current?.focus();
  }
  async function submit(index?: number) {
    const config = settings.data!;
    if (index === undefined && rows.some(row => !new RegExp(config.model_pattern).test(row.model.trim()))) {
      setError(t("Periksa URL, model dan kunci API untuk setiap router."));
      return;
    }
    keepFocus();
    setBusy(true);
    clear();
    if (index !== undefined) setTested({ row: index, ok: true, text: t("Menguji…") });
    else setNotice(t("Menyimpan…"));
    try {
      if (index !== undefined) {
        const result = await unwrap(api.POST("/v1/owner/chat-routes/test", { body: connectionBody(rows[index]) }));
        if (result.outcome !== "ok") {
          setTested({ row: index, text: t("Periksa URL dan kunci router, lalu uji lagi.") });
          return;
        }
        setModels((old) => ({ ...old, [rows[index].base_url]: result.models }));
        setTested({ row: index, ok: true, text: t("Tersambung. {count} model tersedia.", { count: result.models.length }) });
      } else {
        await unwrap(api.PUT(path, { body: rows.map(connectionBody) }));
        onDraft({ value: rows.map(({ base_url, model }) => ({ base_url, model })), saved: true });
        settings.reload();
        setNotice(t("Pengaturan chat disimpan."));
      }
    } catch (e) {
      setNotice(undefined);
      const text = e instanceof ApiError && e.code === "chat.duplicate" ? t("Gunakan URL berbeda untuk setiap router.") : t("Periksa URL, model dan kunci API untuk setiap router.");
      if (index !== undefined) setTested({ row: index, text });
      else setError(text);
    } finally {
      setBusy(false);
    }
  }
  return <Loaded resource={settings} what={t("router chat")}>
      {(config) => <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <fieldset disabled={busy} className="grid min-w-0 gap-3">
          {!rows.length && <p>{t("Tanpa router chat, tugas AI ditahan. Akuisisi memakai pengaturan sebelumnya.")}</p>}
          {!rows.length && config.legacy && <Button type="button" variant="outline" onClick={() => edit([config.legacy!])}>{t("Gunakan router akuisisi")}</Button>}
          {rows.map((row, i) => {
            const saved = [...config.routes, config.legacy].some((old) => old?.base_url === row.base_url);
            return <fieldset key={i} className="grid min-w-0 gap-3">
              <legend className="mb-2 font-bold">{i === 0 ? t("Router utama") : t("Router cadangan {n}", { n: i })}</legend>
              <ConnectionFields value={row} keySaved={saved} urlLimit={config.url_limit} keyLimit={config.key_limit} modelPattern={config.model_pattern} onChange={(patch) => update(i, patch)} onTest={() => void submit(i)}>
                {i > 0 && <Button type="button" variant="outline" onClick={() => { const next = [...rows]; [next[i-1], next[i]] = [row, rows[i-1]]; edit(next); }}>{t("Naikkan prioritas")}</Button>}
                <Button type="button" variant="outline" onClick={() => edit(rows.filter((_, j) => i !== j))}>{t("Hapus")}</Button>
              </ConnectionFields>
              {tested?.row === i && <p className={tested.ok ? "m-0 font-bold" : "failure m-0"} role={tested.ok ? "status" : "alert"}>{tested.text}</p>}
            </fieldset>;
          })}
          <div className="flex flex-wrap gap-2">
            {rows.length < config.max_routes && <Button type="button" variant="outline" onClick={() => edit([...rows, {base_url:"", model:""}])}>{t("Tambah router chat")}</Button>}
            <Button type="submit" disabled={!dirty}>{t("Simpan router chat")}</Button>
            {dirty && <Button type="button" variant="outline" onClick={discard}>{t("Buang perubahan")}</Button>}
            {rows.length > 0 && <Button type="button" variant="outline" onClick={() => edit([])}>{t("Hapus semua router")}</Button>}
          </div>
        </fieldset>
        <UnsavedNote show={dirty} />
        <p ref={noticeRef} tabIndex={-1} role="status">
          {notice}{" "}
          {notice === t("Pengaturan chat disimpan.") && rows.length > 0 && <a href="#/studio/baru">{t("Lanjut membuat video")}</a>}
        </p>
        {error && <p role="alert">{error}</p>}
      </form>}
    </Loaded>;
}
