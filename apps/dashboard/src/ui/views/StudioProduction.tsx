import { useCallback, useId, useState, type FormEvent } from "react";
import { VideoDownload } from "./VideoDownload";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { count, dollars, duration, recent, rupiah, size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate, useT } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Icon } from "../icons";
import { PagerBar } from "../Paged";
import { Code, Loaded, Table } from "../parts";
import { kindLabel } from "../studioLabels";
import { sortChoices, ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";

type Row = Schemas["ProductionRow"];
type Model = Schemas["ProductionModelUse"];

const unknown = () => translate("tidak diketahui");

/** A measured time, or "unknown"; under a second is still a measurement. */
function seconds(value: number | null) {
  if (value === null) return unknown();
  return value < 1 ? translate("di bawah 1 detik") : duration(value);
}

/** Money by how sure we are. Nothing reported is "unknown", never $0. */
export function Spend({ row }: { row: Pick<Row, "spend"> }) {
  const { actual_usd: actual, estimated_usd: estimated, estimated_idr: tokens, unknown_attempts: missing } = row.spend;
  return (
    <>
      {actual !== null && <span className="block">{translate("Aktual {amount}", { amount: dollars(actual) })}</span>}
      {estimated !== null && <span className="block">{translate("Perkiraan {amount}", { amount: dollars(estimated) })}</span>}
      {tokens !== null && <span className="block">{translate("Perkiraan {amount}", { amount: rupiah(tokens) })}</span>}
      {actual === null && estimated === null && tokens === null && <span className="block">{unknown()}</span>}
      {missing > 0 && <small className="block muted">{translate("{count} percobaan tanpa biaya tercatat", { count: missing })}</small>}
    </>
  );
}

export function Tokens({ row }: { row: Pick<Row, "tokens"> }) {
  const { input_tokens: input, output_tokens: output, unknown_attempts: missing } = row.tokens;
  return (
    <>
      {input === null && output === null
        ? unknown()
        : translate("{input} masuk, {output} keluar", {
            input: input === null ? unknown() : count(input),
            output: output === null ? unknown() : count(output),
          })}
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
            <h4>{t("Durasi per tahap pada revisi saat ini")}</h4>
            <Table
              cards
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
            <h4>{t("Riwayat percobaan")}</h4>
            <Table
              cards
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
            <h4>{t("Kejadian pemulihan")}</h4>
            <Table
              cards
              caption={t("Kejadian pemulihan")}
              columns={[t("Kapan"), t("Kejadian"), t("Alasan")]}
              empty={t("Tidak ada kejadian pemulihan.")}
              rows={data.recovery.map((e, index) => ({
                key: index,
                cells: [when(e.at), <code translate="no">{e.action}</code>, e.reason_code ? <Code>{e.reason_code}</Code> : "—"],
              }))}
            />
            <h4>{t("Berkas hasil")}</h4>
            <Table
              cards
              caption={t("Berkas hasil")}
              columns={[t("Jenis"), t("Revisi"), t("Status"), t("Ukuran")]}
              empty={t("Belum ada berkas hasil.")}
              rows={data.outputs.map((o) => ({
                key: o.artifact_id,
                cells: [
                  <div className="grid justify-items-start gap-1">
                    <code translate="no">{o.artifact_type}</code>
                    <VideoDownload {...o} id={o.artifact_id} title={data.video.title} />
                  </div>,
                  o.video_revision,
                  <code translate="no">{o.state}</code>,
                  size(o.size_bytes),
                ],
              }))}
            />
          </>
        )}
      </Loaded>
    </section>
  );
}

/** key, header, the server's sort name */
const COLUMNS = [
  ["video", "Video", "title"],
  ["started", "Mulai", "started"],
  ["duration", "Durasi produksi", undefined],
  ["attempts", "Percobaan", undefined],
  ["model", "Model", undefined],
  ["tokens", "Token", undefined],
  ["cost", "Biaya", undefined],
  ["detail", "Rincian", undefined],
] as const;
const SORTS = ["title", "started"] as const;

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
  const page = Math.max(1, Number(query.get("page")) || 1);
  const view = useView("studio_production", { pageSize: 25, sorts: [...SORTS] });
  const sort = SORTS.find((value) => value === view.sort);
  const { order, pageSize } = view;
  const [opened, setOpened] = useState<boolean>();
  // A link that filters opens the filters, so what narrows the list is in sight.
  const active = [schedule, model, from, to].filter(Boolean).length;
  const filtersOpen = opened ?? active > 0;
  const open = query.get("rincian") ?? "";
  const load = useCallback(
    () =>
      unwrap(
        api.GET("/v1/owner/studio/production", {
          params: {
            query: {
              page,
              page_size: pageSize,
              sort,
              order,
              video: video || undefined,
              schedule_key: schedule || undefined,
              model: model || undefined,
              from_date: from || undefined,
              to_date: to || undefined,
            },
          },
        }),
      ),
    [page, pageSize, sort, order, video, schedule, model, from, to],
  );
  const list = useResource(useWhenReady(view.ready, load));

  const apply = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = (name: string) => String(form.get(name) ?? "").trim();
    setQuery({ pv: value("pv"), ps: value("ps"), pm: value("pm"), pf: value("pf"), pt: value("pt"), page: undefined });
  };

  return (
    <section>
      <h2>{t("Produksi per Video")}</h2>
      <p className="muted">{t("Waktu, percobaan, model, token, dan biaya dari catatan yang ada. Periode memakai tanggal UTC mulai produksi.")}</p>
      <form onSubmit={apply} role="search" key={[video, schedule, model, from, to].join("|")}>
        <div className="mb-3 flex flex-wrap gap-2">
          <Input
            name="pv"
            type="search"
            className="min-w-0 flex-1 basis-48"
            defaultValue={video}
            maxLength={100}
            aria-label={t("Cari di {name}", { name: t("Produksi per Video") })}
            placeholder={t("Judul atau ID")}
          />
          <Button type="submit" variant="outline">
            {t("Cari")}
          </Button>
          <Button type="button" variant="outline" aria-expanded={filtersOpen} aria-controls={ids[4]} onClick={() => setOpened(!filtersOpen)}>
            <Icon name="sliders" size={16} /> {active ? t("Filter ({count})", { count: active }) : t("Filter")}
          </Button>
        </div>
        <div className="filter" id={ids[4]} hidden={!filtersOpen}>
          <label htmlFor={ids[0]}>{t("Jadwal")}</label>
          <NativeSelect id={ids[0]} name="ps" defaultValue={schedule}>
            <option value="">{t("Semua")}</option>
            {schedule && !list.data?.schedules.some((s) => s.schedule_key === schedule) && <option value={schedule}>{schedule}</option>}
            {list.data?.schedules.map((s) => (
              <option key={s.schedule_key} value={s.schedule_key}>
                {s.display_name ?? s.schedule_key}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1]}>{t("Model")}</label>
          <NativeSelect id={ids[1]} name="pm" defaultValue={model}>
            <option value="">{t("Semua")}</option>
            {model && !list.data?.models.includes(model) && <option value={model}>{model}</option>}
            {list.data?.models.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[2]}>{t("Dari tanggal")}</label>
          <Input id={ids[2]} name="pf" type="date" defaultValue={from} />
          <label htmlFor={ids[3]}>{t("Sampai tanggal")}</label>
          <Input id={ids[3]} name="pt" type="date" defaultValue={to} />
          <Button type="submit" variant="outline">
            {t("Terapkan")}
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={() => setQuery({ pv: undefined, ps: undefined, pm: undefined, pf: undefined, pt: undefined, page: undefined })}
          >
            {t("Atur ulang")}
          </Button>
        </div>
      </form>
      <ViewOptions
        view={view}
        sorts={sortChoices([{ key: "title", label: t("Video") }, { key: "started", label: t("Mulai"), time: true }])}
        columns={COLUMNS.slice(1, -1).map(([key, label]) => [key, t(label)])}
      />
      <Loaded resource={list} what={t("data produksi")}>
        {(data) => (
          <>
            <Table
              paged={false}
              cards
              // The server's own order, shown on its header until the account chooses one.
              view={{ ...view, sort: sort ?? "started", order: sort ? order : "desc" }}
              sorts={COLUMNS.map(([, , by]) => by)}
              hidden={COLUMNS.flatMap(([key], index) => (view.hidden.has(key) ? [index] : []))}
              caption={t("Produksi per Video")}
              columns={COLUMNS.map(([, label]) => t(label))}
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
                  recent(row.started_at),
                  row.production_seconds === null ? t("belum selesai") : seconds(row.production_seconds),
                  <>
                    {row.attempts}
                    <small className="block muted">
                      {t("{retries} ulang, {recoveries} pemulihan", { retries: row.retries, recoveries: row.recoveries })}
                    </small>
                  </>,
                  models(row.models),
                  <Tokens row={row} />,
                  <Spend row={row} />,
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
            <PagerBar page={page} size={data.page_size} total={data.total} onChange={(next) => setQuery({ page: String(next) })} />
          </>
        )}
      </Loaded>
      {open && <Detail videoId={open} onClose={() => setQuery({ rincian: undefined })} />}
    </section>
  );
}
