import { useCallback, useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { useHashQuery, useResource } from "../hooks";
import { useT } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Paged } from "../Paged";
import { Loaded, Table } from "../parts";
import { intlLocale } from "../preferences";
import { modeLabel, taskStatusLabel } from "../studioLabels";
import { SectionCard } from "./SectionCard";

type Calendar = Schemas["StudioCalendarView"];
type Fired = Schemas["CalendarFired"];
type ManualActual = Schemas["CalendarManualActual"];
type Publication = Schemas["CalendarPublication"];
type Schedule = Schemas["CalendarSchedule"];
type Conflict = Schemas["CalendarConflict"] | null | undefined;
type ViewMode = "month" | "week" | "agenda";

function localTime(value: string, timeZone = "Asia/Jakarta"): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat(intlLocale(), { dateStyle: "medium", timeStyle: "short", timeZone }).format(date);
  } catch {
    return date.toLocaleString(intlLocale());
  }
}

function conflictNote(conflict: Conflict, t: (text: string, values?: Record<string, string | number>) => string): ReactNode {
  if (!conflict) return null;
  const text = conflict.kind === "duplicate_topic"
    ? t("Judul sudah ada, jadwal akan menolaknya: {detail}", { detail: conflict.detail })
    : t("Selesai tanpa membuat permintaan: {detail}", { detail: conflict.detail });
  return <small className="block muted">{text}</small>;
}

function ScheduleLine({ item }: { item: Schedule }) {
  const t = useT();
  return <p className="m-0"><strong>{item.display_name ?? item.schedule_key}</strong> <code translate="no">{item.cron}</code>{" "}<span className="muted">{item.timezone}, {t("mode")} {modeLabel(item.mode)}{item.active ? "" : t(", tidak aktif")}{item.shadow ? t(", shadow") : ""}{item.archived_at ? t(", diarsipkan") : ""}</span>{" "}<span className="muted">· {item.planned_topic ? t("topik tetap") : t("topik dipilih saat jadwal berjalan")}{item.planned_topic ? <> <em>{item.planned_topic}</em></> : null}</span></p>;
}

function Status({ status }: { status: string | null | undefined }) {
  const t = useT();
  return status ? <span className={`badge ${editorialTone(status)}`}>{editorialLabel(status)}</span> : <span className="muted">{t("Belum ada Video")}</span>;
}

function ManualRows({ items }: { items: ManualActual[] }) {
  const t = useT();
  return <Table caption={t("Permintaan manual aktual")} columns={[t("Waktu dibuat"), t("Permintaan"), t("Bahasa dan format"), t("Status produksi"), t("Video")]} empty={t("Belum ada permintaan manual dalam rentang ini.")} rows={items.map((item) => ({ key: item.request_id, cells: [<>{localTime(item.created_at)}<small className="block muted">{t("Manual · aktual")}</small></>, <>{item.title ?? item.request_id}<small className="block muted">{item.status}</small></>, [item.request_language, item.format].filter(Boolean).join(" · "), <><Status status={item.editorial_status} />{item.video_revision ? <small className="block muted">{t("Revisi {revision}", { revision: item.video_revision })}</small> : null}</>, item.video_id ? <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>{item.video_id}</a> : <span className="muted">{t("Belum ada Video")}</span>] }))} />;
}

function FiredRows({ items }: { items: Fired[] }) {
  const t = useT();
  return <Table caption={t("Kejadian yang sudah berjalan")} columns={[t("Kapan"), t("Jadwal"), t("Topik"), t("Hasil"), t("Status produksi"), t("Video")]} empty={t("Belum ada kejadian di rentang ini.")} rows={items.map((item) => ({ key: `${item.schedule_key}/${item.slot}`, cells: [<>{localTime(item.fires_at, item.timezone)}{item.kind === "manual" ? <small className="block muted">{t("dijalankan manual")}</small> : null}</>, <code translate="no">{item.schedule_key}</code>, <>{item.title ?? <span className="muted">{t("belum ditentukan")}</span>}{conflictNote(item.conflict, t)}</>, <>{taskStatusLabel(item.task_status)}{item.hold_reason ? <small className="block muted">{item.hold_reason}</small> : null}</>, <><Status status={item.editorial_status} />{item.video_revision ? <small className="block muted">{t("Revisi {revision}", { revision: item.video_revision })}</small> : null}</>, item.video_id ? <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>{item.video_id}</a> : item.request_id ? <span className="muted">{t("permintaan dibuat, Video belum ada")}</span> : <span className="muted">—</span>] }))} />;
}

function Publications({ items }: { items: Publication[] }) {
  const t = useT();
  return <Table caption={t("Publikasi aktual")} columns={[t("Waktu terbit"), t("Video"), t("Tujuan"), t("Tautan")]} empty={t("Belum ada publikasi dalam rentang ini.")} rows={items.map((item) => ({ key: item.publication_id, cells: [localTime(item.published_at), <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>{item.video_id}</a>, item.destination, item.remote_url ? <a href={item.remote_url} target="_blank" rel="noreferrer">{t("Buka publikasi")}</a> : <span className="muted">—</span>] }))} />;
}

function CalendarGrid({ data, anchor, mode }: { data: Calendar; anchor: Date; mode: ViewMode }) {
  const t = useT();
  const from = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth(), 1) : new Date(anchor);
  const to = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth() + 1, 1) : new Date(anchor.getTime() + (mode === "week" ? 7 : 30) * 86_400_000);
  if (mode === "week") from.setDate(from.getDate() - from.getDay());
  const rows = [
    ...(data.upcoming ?? []).map((item) => ({ at: item.fires_at, label: item.planned_topic ?? t("belum ditentukan"), kind: t("Terjadwal"), key: `u-${item.schedule_key}-${item.slot}` })),
    ...(data.fired ?? []).map((item) => ({ at: item.fires_at, label: item.title ?? item.schedule_key, kind: taskStatusLabel(item.task_status), key: `f-${item.schedule_key}-${item.slot}` })),
    ...(data.manual_actuals ?? []).map((item) => ({ at: item.created_at, label: item.title ?? item.request_id, kind: t("Manual · aktual"), key: `m-${item.request_id}` })),
    ...(data.publications ?? []).map((item) => ({ at: item.published_at, label: item.video_id, kind: t("Terbit"), key: `p-${item.publication_id}` })),
  ].filter((item) => { const date = new Date(item.at); return date >= from && date < to; }).sort((a, b) => a.at.localeCompare(b.at));
  return <Table caption={mode === "month" ? t("Tampilan bulan") : mode === "week" ? t("Tampilan minggu") : t("Agenda")} columns={[t("Kapan"), t("Kejadian"), t("Detail")]} empty={t("Tidak ada kegiatan di periode ini.")} rows={rows.map((item) => ({ key: item.key, cells: [localTime(item.at), item.kind, item.label] }))} />;
}

export function StudioCalendar() {
  const t = useT();
  const ids = [useId(), useId()];
  const [query, setQuery] = useHashQuery();
  const rawMode = query.get("view");
  const mode: ViewMode = rawMode === "week" || rawMode === "agenda" ? rawMode : "month";
  const parsedAnchor = new Date(query.get("date") ?? new Date().toISOString());
  const anchor = Number.isNaN(parsedAnchor.getTime()) ? new Date() : parsedAnchor;
  const start = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth(), 1) : new Date(anchor);
  if (mode === "week") start.setDate(start.getDate() - start.getDay());
  else if (mode === "agenda") start.setHours(0, 0, 0, 0);
  const end = mode === "month" ? new Date(start.getFullYear(), start.getMonth() + 1, 1) : new Date(start.getTime() + (mode === "week" ? 7 : 30) * 86_400_000);
  const fromTime = start.toISOString();
  const toTime = end.toISOString();
  const scheduleKey = query.get("schedule") || undefined;
  const category = query.get("category") || undefined;
  const language = query.get("language") || undefined;
  const videoFormat = query.get("format") || undefined;
  const status = query.get("status") || undefined;
  const profileKey = query.get("profile") || undefined;
  const load = useCallback(() => unwrap(api.GET("/v1/owner/studio/calendar", { params: { query: { from_time: fromTime, to_time: toTime, schedule_key: scheduleKey, category, language, video_format: videoFormat, status, profile_key: profileKey } } })), [fromTime, toTime, scheduleKey, category, language, videoFormat, status, profileKey]);
  const calendar = useResource<Calendar>(load, false);
  const shift = (amount: number) => { const date = new Date(anchor); if (mode === "month") date.setMonth(date.getMonth() + amount); else date.setDate(date.getDate() + amount * (mode === "week" ? 7 : 30)); setQuery({ date: date.toISOString() }); };
  return <div className="grid gap-3">
    <section className="panel" aria-labelledby={ids[0]}>
      <header className="panel-head"><div><h2 id={ids[0]}>{t("Rentang waktu")}</h2><p>{t("Jadwal yang akan datang dan apa yang sudah berjalan. Topik yang belum dipilih jadwal ditandai belum ditentukan, bukan ditebak.")}</p></div></header>
      <div className="filter" role="group" aria-label={t("Navigasi kalender")}>
        <Button variant="outline" onClick={() => shift(-1)}>{t("Periode sebelumnya")}</Button><Button variant="outline" onClick={() => setQuery({ date: new Date().toISOString() })}>{t("Hari ini")}</Button><Button variant="outline" onClick={() => shift(1)}>{t("Periode berikutnya")}</Button>
        <NativeSelect aria-label={t("Tampilan kalender")} value={mode} onChange={(event) => setQuery({ view: event.target.value })}><option value="month">{t("Bulan")}</option><option value="week">{t("Minggu")}</option><option value="agenda">{t("Agenda")}</option></NativeSelect>
        <NativeSelect aria-label={t("Jadwal")} value={scheduleKey ?? ""} onChange={(event) => setQuery({ schedule: event.target.value })}><option value="">{t("Semua jadwal")}</option>{calendar.data?.schedules.map((item) => <option key={item.schedule_key} value={item.schedule_key}>{item.display_name ?? item.schedule_key}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Kategori")} value={category ?? ""} onChange={(event) => setQuery({ category: event.target.value })}><option value="">{t("Semua kategori")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.category).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Bahasa")} value={language ?? ""} onChange={(event) => setQuery({ language: event.target.value })}><option value="">{t("Semua bahasa")}</option>{[...new Set([...(calendar.data?.schedules.map((item) => item.language) ?? []), ...(calendar.data?.manual_actuals.map((item) => item.request_language) ?? [])].filter((value): value is string => Boolean(value)))].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Format")} value={videoFormat ?? ""} onChange={(event) => setQuery({ format: event.target.value })}><option value="">{t("Semua format")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.format).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Status produksi")} value={status ?? ""} onChange={(event) => setQuery({ status: event.target.value })}><option value="">{t("Semua status")}</option>{[...new Set([...(calendar.data?.fired.map((item) => item.editorial_status) ?? []), ...(calendar.data?.manual_actuals.map((item) => item.editorial_status) ?? [])].filter((value): value is string => Boolean(value)))].map((value) => <option key={value} value={value}>{editorialLabel(value)}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Profil")} value={profileKey ?? ""} onChange={(event) => setQuery({ profile: event.target.value })}><option value="">{t("Semua profil")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.profile_key).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <Button variant="outline" asChild><a href="#/pengaturan/publikasi">{t("Kelola jadwal")}</a></Button>
      </div>
    </section>
    <Loaded resource={calendar} what={t("kalender")}>{(data) => <>
      <SectionCard icon="calendar" title={mode === "month" ? t("Tampilan bulan") : mode === "week" ? t("Tampilan minggu") : t("Agenda")} note={`${start.toLocaleDateString(intlLocale())} – ${new Date(end.getTime() - 1).toLocaleDateString(intlLocale())}`}><CalendarGrid data={data} anchor={anchor} mode={mode} /></SectionCard>
      <SectionCard icon="clock" title={t("Jadwal")} note={t("Pola cron, zona waktu, dan topik tetap bila ada.")}>{data.schedules.length ? <Paged items={data.schedules}>{(shown) => <div className="grid gap-2">{shown.map((item) => <ScheduleLine key={item.schedule_key} item={item} />)}</div>}</Paged> : <p className="empty">{t("Belum ada jadwal.")}</p>}</SectionCard>
      <SectionCard icon="list" title={t("Sudah berjalan")} note={t("Apa yang benar-benar dijalankan jadwal, termasuk hasil dan benturannya.")}><FiredRows items={data.fired} /></SectionCard>
      <SectionCard icon="list" title={t("Permintaan manual aktual")} note={t("Permintaan manual ditampilkan pada waktu dibuat, bukan sebagai jadwal rencana.")}><ManualRows items={data.manual_actuals} /></SectionCard>
      <SectionCard icon="play" title={t("Publikasi aktual")} note={t("Waktu terbit berasal dari catatan publikasi aktual.")}><Publications items={data.publications} /></SectionCard>
    </>}</Loaded>
  </div>;
}
