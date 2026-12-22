import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useKeepFocus, type Resource } from "../hooks";
import { useT } from "../i18n";
import { Loaded } from "../parts";
import { ConnectionFields, connectionBody, type Connection as Row } from "./ConnectionFields";

const path = "/v1/owner/chat-routes";

export function ChatRoutes({ settings }: { settings: Resource<Schemas["ChatSettings"]> }) {
  const t = useT();
  const [draft, setDraft] = useState<Row[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const { keep: keepFocus, fallback: noticeRef } = useKeepFocus<HTMLParagraphElement>(busy);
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
    keepFocus();
    setBusy(true);
    setError(undefined);
    setNotice(index !== undefined ? t("Menguji…") : t("Menyimpan…"));
    try {
      if (index !== undefined) {
        const result = await unwrap(api.POST("/v1/owner/chat-routes/test", { body: connectionBody(rows[index]) }));
        if (result.outcome !== "ok") {
          setNotice(undefined);
          setError(t("Periksa URL dan kunci router, lalu uji lagi."));
          return;
        }
        update(index, { models: result.models });
        setNotice(t("Tersambung. {count} model tersedia.", { count: result.models.length }));
      } else {
        await unwrap(api.PUT(path, { body: rows.map(connectionBody) }));
        setDraft(rows.map(({ base_url, model }) => ({ base_url, model })));
        settings.reload();
        setNotice(t("Pengaturan chat disimpan."));
      }
    } catch (e) {
      setNotice(undefined);
      setError(e instanceof ApiError && e.code === "chat.duplicate" ? t("Gunakan URL berbeda untuk setiap router.") : t("Periksa URL, model dan kunci API untuk setiap router."));
    } finally {
      setBusy(false);
    }
  }
  return <Loaded resource={settings} what={t("router chat")}>
      {(config) => <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <fieldset disabled={busy} className="grid min-w-0 gap-3">
          {!rows.length && <p>{t("Tanpa router bersama, runner dan akuisisi memakai pengaturan sebelumnya.")}</p>}
          {!rows.length && config.legacy && <Button type="button" variant="outline" onClick={() => edit([config.legacy!])}>{t("Gunakan router akuisisi")}</Button>}
          {rows.map((row, i) => {
            const saved = [...config.routes, config.legacy].some((old) => old?.base_url === row.base_url);
            return <fieldset key={i} className="grid min-w-0 gap-3">
              <legend className="mb-2 font-bold">{i === 0 ? t("Router utama") : t("Router cadangan {n}", { n: i })}</legend>
              <ConnectionFields value={row} keySaved={saved} urlLimit={config.url_limit} keyLimit={config.key_limit} modelPattern={config.model_pattern} onChange={(patch) => update(i, patch)} onTest={() => void submit(i)}>
                {i > 0 && <Button type="button" variant="outline" onClick={() => { const next = [...rows]; [next[i-1], next[i]] = [row, rows[i-1]]; edit(next); }}>{t("Naikkan prioritas")}</Button>}
                <Button type="button" variant="outline" onClick={() => edit(rows.filter((_, j) => i !== j))}>{t("Hapus")}</Button>
              </ConnectionFields>
            </fieldset>;
          })}
          <div className="flex flex-wrap gap-2">
            {rows.length < config.max_routes && <Button type="button" variant="outline" onClick={() => edit([...rows, {base_url:"", model:""}])}>{t("Tambah router chat")}</Button>}
            <Button type="submit" disabled={!draft}>{t("Simpan router chat")}</Button>
            {rows.length > 0 && <Button type="button" variant="outline" onClick={() => edit([])}>{t("Kembali ke konfigurasi lama")}</Button>}
          </div>
        </fieldset>
        <p ref={noticeRef} tabIndex={-1} role="status">{notice}</p>
        {error && <p role="alert">{error}</p>}
      </form>}
    </Loaded>;
}
