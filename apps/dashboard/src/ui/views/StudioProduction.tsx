import { useCallback, useId, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { dollars, duration, size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate, useT } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Code, Loaded, Table } from "../parts";
import { kindLabel } from "../studioLabels";

type Row = Schemas["ProductionRow"];
type Model = Schemas["ProductionModelUse"];

const unknown = () => translate("tidak diketahui");

/** A measured time, or "unknown"; under a second is still a measurement. */
function seconds(value: number | null) {
  if (value === null) return unknown();
  return value < 1 ? translate("di bawah 1 detik") : duration(value);
}

/** Money by how sure we are. Nothing reported is "unknown", never $0. */
function spend(row: Row) {
  const { actual_usd: actual, estimated_usd: estimated, unknown_attempts: missing } = row.spend;
  return (
    <>
      {actual !== null && <span className="block">{translate("Aktual {amount}", { amount: dollars(actual) })}</span>}
      {estimated !== null && <span className="block">{translate("Perkiraan {amount}", { amount: dollars(estimated) })}</span>}
      {actual === null && estimated === null && <span className="block">{unknown()}</span>}
      {missing > 0 && <small className="block muted">{translate("{count} percobaan tanpa biaya tercatat", { count: missing })}</small>}
    </>
  );
}

function tokens(row: Row) {
  const { input_tokens: input, output_tokens: output, unknown_attempts: missing } = row.tokens;
  return (
    <>
      {input === null && output === null
        ? unknown()
        : translate("{input} masuk, {output} keluar", { input: input ?? unknown(), output: output ?? unknown() })}
      {missing > 0 && <small className="block muted">{translate("{count} percobaan tanpa token tercatat", { count: missing })}</small>}
    </>
  );
}

function models(found: Model[]) {
  if (found.length === 0) return unknown();
  return found.map((m) => (
    <span className="block" key={`${m.source}/${m.engine}/${m.model}`}>
      <code translate="no">{m.model ?? unknown()}</code>
      <small className="muted">
        {" "}
        {[m.source === "image" ? translate("gambar") : m.engine, m.router && translate("router {router}", { router: m.router })]
          .filter(Boolean)
          .join(", ")}
      </small>
    </span>
  ));
}

function Detail({ videoId, onClose }: { videoId: string; onClose: () => void }) {
  const t = useT();
  const found = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/production/{video_id}", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  const area = (value: "editorial" | "media", stage: string) =>
    value === "editorial" ? kindLabel(stage) : <code translate="no">{stage}</code>;
  return (
    <section aria-labelledby="studio-production-detail-h" className="grid gap-2">
      <h3 id="studio-production-detail-h">
        {t("Rincian produksi")} <code translate="no">{videoId}</code>
      </h3>
      <div className="actions">
        <Button type="button" variant="outline" onClick={onClose}>
          {t("Tutup rincian")}
        </Button>
        <Button asChild variant="outline">
          <a href={`#/studio/${encodeURIComponent(videoId)}`}>{t("Buka Video")}</a>
        </Button>
      </div>
      <Loaded resource={found} what={t("rincian produksi")}>
        {(data) => (
          <>
            <Table
              caption={t("Durasi per tahap pada revisi saat ini")}
              columns={[t("Tahap"), t("Percobaan"), t("Ulang"), t("Waktu kerja")]}
              empty={t("Belum ada tahap pada revisi saat ini.")}
              rows={data.stages.map((s) => ({
                key: `${s.area}/${s.stage}`,
                cells: [
                  area(s.area, s.stage),
                  s.attempts,
                  s.retries,
                  <>
                    {seconds(s.seconds)}
                    {s.untimed_attempts > 0 && s.seconds !== null && (
                      <small className="block muted">{t("{count} percobaan tanpa waktu", { count: s.untimed_attempts })}</small>
                    )}
                  </>,
                ],
              }))}
            />
            <Table
              caption={t("Riwayat percobaan")}
              columns={[t("Kapan"), t("Tahap"), t("Hasil"), t("Waktu kerja"), t("Model")]}
              empty={t("Belum ada percobaan.")}
              rows={data.attempts.map((a) => ({
                key: `${a.task_id}/${a.number}`,
                cells: [
                  a.started_at ? when(a.started_at) : unknown(),
                  <>
                    {area(a.area, a.stage)} #{a.number}
                    {a.superseded && <small className="block muted">{t("Digantikan, bukan produksi aktif")}</small>}
                  </>,
                  <>
                    <code translate="no">{a.outcome ?? "running"}</code>
                    {a.reason_code && <small className="block"><Code>{a.reason_code}</Code></small>}
                  </>,
                  seconds(a.seconds),
                  a.area === "media" ? unknown() : models(a.models),
                ],
              }))}
            />
            <Table
              caption={t("Kejadian pemulihan")}
              columns={[t("Kapan"), t("Kejadian"), t("Alasan")]}
              empty={t("Tidak ada kejadian pemulihan.")}
              rows={data.recovery.map((e, index) => ({
                key: index,
                cells: [when(e.at), <code translate="no">{e.action}</code>, e.reason_code ? <Code>{e.reason_code}</Code> : "—"],
              }))}
            />
            <Table
              caption={t("Berkas hasil")}
              columns={[t("Jenis"), t("Revisi"), t("Status"), t("Ukuran")]}
              empty={t("Belum ada berkas hasil.")}
              rows={data.outputs.map((o) => ({
                key: o.artifact_id,
                cells: [<code translate="no">{o.artifact_type}</code>, o.video_revision, <code translate="no">{o.state}</code>, size(o.size_bytes)],
              }))}
            />
          </>
        )}
      </Loaded>
    </section>
  );
}

/** Duration, attempts, models, tokens and cost of each Video, filtered by the server. */
export function StudioProduction() {
  const t = useT();
  const ids = [useId(), useId(), useId(), useId(), useId()];
  const [query, setQuery] = useHashQuery();
  const video = query.get("pv") ?? "";
  const schedule = query.get("ps") ?? "";
  const model = query.get("pm") ?? "";
  const from = query.get("pf") ?? "";
  const to = query.get("pt") ?? "";
  const page = Math.max(1, Number(query.get("pp")) || 1);
  const open = query.get("rincian") ?? "";
  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/studio/production", {
            params: {
              query: {
                page,
                video: video || undefined,
                schedule_key: schedule || undefined,
                model: model || undefined,
                from_date: from || undefined,
                to_date: to || undefined,
              },
            },
          }),
        ),
      [page, video, schedule, model, from, to],
    ),
  );

  const apply = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = (name: string) => String(form.get(name) ?? "").trim();
    setQuery({ pv: value("pv"), ps: value("ps"), pm: value("pm"), pf: value("pf"), pt: value("pt"), pp: undefined });
  };

  return (
    <section aria-labelledby="studio-production-h" className="panel">
      <header className="panel-head">
        <div>
          <h2 id="studio-production-h">{t("Produksi per Video")}</h2>
          <p>{t("Waktu, percobaan, model, token, dan biaya dari catatan yang ada. Periode memakai tanggal UTC mulai produksi.")}</p>
        </div>
      </header>
      <form onSubmit={apply} role="search" className="filter" key={[video, schedule, model, from, to].join("|")}>
        <label htmlFor={ids[0]}>{t("Video")}</label>
        <Input id={ids[0]} name="pv" defaultValue={video} maxLength={100} placeholder={t("Judul atau ID")} />
        <label htmlFor={ids[1]}>{t("Jadwal")}</label>
        <NativeSelect id={ids[1]} name="ps" defaultValue={schedule}>
          <option value="">{t("Semua")}</option>
          {schedule && !list.data?.schedules.some((s) => s.schedule_key === schedule) && <option value={schedule}>{schedule}</option>}
          {list.data?.schedules.map((s) => (
            <option key={s.schedule_key} value={s.schedule_key}>
              {s.display_name ?? s.schedule_key}
            </option>
          ))}
        </NativeSelect>
        <label htmlFor={ids[2]}>{t("Model")}</label>
        <NativeSelect id={ids[2]} name="pm" defaultValue={model}>
          <option value="">{t("Semua")}</option>
          {model && !list.data?.models.includes(model) && <option value={model}>{model}</option>}
          {list.data?.models.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </NativeSelect>
        <label htmlFor={ids[3]}>{t("Dari tanggal")}</label>
        <Input id={ids[3]} name="pf" type="date" defaultValue={from} />
        <label htmlFor={ids[4]}>{t("Sampai tanggal")}</label>
        <Input id={ids[4]} name="pt" type="date" defaultValue={to} />
        <Button type="submit" variant="outline">
          {t("Terapkan")}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => setQuery({ pv: undefined, ps: undefined, pm: undefined, pf: undefined, pt: undefined, pp: undefined })}
        >
          {t("Atur ulang")}
        </Button>
      </form>
      <Loaded resource={list} what={t("data produksi")}>
        {(data) => (
          <>
            <Table
              paged={false}
              caption={t("Produksi per Video")}
              columns={[t("Video"), t("Durasi produksi"), t("Percobaan"), t("Model"), t("Token"), t("Biaya"), t("Rincian")]}
              empty={
                video || schedule || model || from || to
                  ? t("Tidak ada Video yang cocok dengan filter ini.")
                  : t("Belum ada produksi tercatat.")
              }
              rows={data.items.map((row) => ({
                key: row.video_id,
                cells: [
                  <>
                    <a href={`#/studio/${encodeURIComponent(row.video_id)}`}>{row.title}</a>
                    <small className="block muted" translate="no">
                      {row.video_id}
                    </small>
                    <span className={`badge ${editorialTone(row.editorial_status)}`}>{editorialLabel(row.editorial_status)}</span>
                  </>,
                  <>
                    {row.production_seconds === null ? t("belum selesai") : seconds(row.production_seconds)}
                    <small className="block muted">{when(row.started_at)}</small>
                  </>,
                  <>
                    {row.attempts}
                    <small className="block muted">
                      {t("{retries} ulang, {recoveries} pemulihan", { retries: row.retries, recoveries: row.recoveries })}
                    </small>
                  </>,
                  models(row.models),
                  tokens(row),
                  spend(row),
                  <Button
                    type="button"
                    variant="outline"
                    aria-expanded={open === row.video_id}
                    aria-label={t("Rincian {video}", { video: row.video_id })}
                    onClick={() => setQuery({ rincian: open === row.video_id ? undefined : row.video_id })}
                  >
                    {t("Rincian")}
                  </Button>,
                ],
              }))}
            />
            <p className="muted">
              {t("{total} Video, halaman {page} dari {pages}", {
                total: data.total,
                page: data.page,
                pages: Math.max(1, Math.ceil(data.total / data.page_size)),
              })}
            </p>
            <nav className="pages" aria-label={t("Halaman produksi")}>
              <Button type="button" variant="outline" disabled={page <= 1} onClick={() => setQuery({ pp: String(page - 1) })}>
                {t("Sebelumnya")}
              </Button>
              <Button type="button" variant="outline" disabled={page * data.page_size >= data.total} onClick={() => setQuery({ pp: String(page + 1) })}>
                {t("Berikutnya")}
              </Button>
            </nav>
          </>
        )}
      </Loaded>
      {open && <Detail videoId={open} onClose={() => setQuery({ rincian: undefined })} />}
    </section>
  );
}
