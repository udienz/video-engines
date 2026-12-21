import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { useT } from "../i18n";
import { Loaded } from "../parts";

type Row = Schemas["RouteInput"] & { models?: string[] };
const path = "/v1/owner/chat-routes";
function input({ base_url, model, api_key }: Row) {
  return { base_url: base_url.trim(), model: model.trim(), api_key: api_key || undefined };
}

export function ChatRoutes() {
  const t = useT();
  const settings = useResource(useCallback(() => unwrap(api.GET(path)), []), false);
  const [draft, setDraft] = useState<Row[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const rows: Row[] = draft ?? settings.data?.routes ?? [];
  function edit(next: Row[]) {
    setDraft(next);
    setError(undefined);
    setNotice(undefined);
  }
  function update(i: number, patch: Partial<Row>) {
    edit(rows.map((row, index) => index === i ? { ...row, ...patch } : row));
  }
  async function submit(index?: number) {
    const config = settings.data!;
    if (index === undefined && rows.some(row => !new RegExp(config.model_pattern).test(row.model.trim()))) {
      setError(t("Periksa URL, model dan kunci API untuk setiap router."));
      return;
    }
    setBusy(true);
    setError(undefined);
    setNotice(undefined);
    try {
      if (index !== undefined) {
        const result = await unwrap(api.POST("/v1/owner/chat-routes/test", { body: input(rows[index]) }));
        if (result.outcome !== "ok") {
          setError(t("Periksa URL dan kunci router, lalu uji lagi."));
          return;
        }
        update(index, { models: result.models });
        setNotice(t("Tersambung. {count} model tersedia.", { count: result.models.length }));
      } else {
        await unwrap(api.PUT(path, { body: rows.map(input) }));
        setDraft(rows.map(({ base_url, model }) => ({ base_url, model })));
        settings.reload();
        setNotice(t("Pengaturan chat disimpan."));
      }
    } catch (e) {
      setError(e instanceof ApiError && e.code === "chat.duplicate" ? t("Gunakan URL berbeda untuk setiap router.") : t("Periksa URL, model dan kunci API untuk setiap router."));
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel">
    <h2>{t("AI dan model")}</h2>
    <Loaded resource={settings} what={t("router chat")}>
      {(config) => <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <p>{t("Studio dan akuisisi memakai router chat yang sama. Model gambar diatur terpisah.")}</p>
        <fieldset disabled={busy} className="grid min-w-0 gap-3">
          {!rows.length && <p>{t("Tanpa router bersama, runner dan akuisisi memakai pengaturan sebelumnya.")}</p>}
          {!rows.length && config.legacy && <Button type="button" variant="outline" onClick={() => edit([config.legacy!])}>{t("Gunakan router akuisisi")}</Button>}
          {rows.map((row, i) => {
            const saved = [...config.routes, config.legacy].some((old) => old?.base_url === row.base_url);
            return <fieldset key={i} className="grid min-w-0 gap-3 md:grid-cols-3">
              <legend>{i === 0 ? t("Router utama") : t("Router cadangan {n}", { n: i })}</legend>
              <label>{t("URL router chat")}<Input type="url" required maxLength={config.url_limit} value={row.base_url} onChange={e => update(i, {base_url:e.target.value, models:undefined, api_key:undefined})} /></label>
              <label>{t("Kunci API chat")}<Input type="password" autoComplete="new-password" required={!saved} maxLength={config.key_limit} placeholder={saved ? t("Kosongkan untuk memakai kunci tersimpan") : undefined} value={row.api_key ?? ""} onChange={e => update(i, {api_key:e.target.value, models:undefined})} /></label>
              <label>{t("Model")}<Input required list={`chat-models-${i}`} value={row.model} onChange={e => update(i, {model:e.target.value})} /></label>
              <datalist id={`chat-models-${i}`}>{row.models?.map(m => <option key={m} value={m} />)}</datalist>
              <div className="flex flex-wrap gap-2 md:col-span-3">
                <Button type="button" variant="outline" onClick={() => void submit(i)}>{t("Uji router chat")}</Button>
                {i > 0 && <Button type="button" variant="outline" onClick={() => { const next = [...rows]; [next[i-1], next[i]] = [row, rows[i-1]]; edit(next); }}>{t("Naikkan prioritas")}</Button>}
                <Button type="button" variant="outline" onClick={() => edit(rows.filter((_, j) => i !== j))}>{t("Hapus")}</Button>
              </div>
            </fieldset>;
          })}
          <div className="flex flex-wrap gap-2">
            {rows.length < config.max_routes && <Button type="button" variant="outline" onClick={() => edit([...rows, {base_url:"", model:""}])}>{t("Tambah router chat")}</Button>}
            <Button type="submit" disabled={!draft}>{t("Simpan router chat")}</Button>
            {rows.length > 0 && <Button type="button" variant="outline" onClick={() => edit([])}>{t("Kembali ke konfigurasi lama")}</Button>}
          </div>
        </fieldset>
        {notice && <p role="status">{notice}</p>}
        {error && <p role="alert">{error}</p>}
      </form>}
    </Loaded>
  </section>;
}
