import { useCallback, useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { useHashQuery, useResource } from "../hooks";
import { useT } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Icon } from "../icons";
import { Loaded } from "../parts";
import { intlLocale } from "../preferences";
import { modeLabel, taskStatusLabel } from "../studioLabels";
import { CalendarTable } from "./CalendarTable";

type Calendar = Schemas["StudioCalendarView"];
type Fired = Schemas["CalendarFired"];
type ManualActual = Schemas["CalendarManualActual"];
type Publication = Schemas["CalendarPublication"];
type Conflict = Schemas["CalendarConflict"] | null | undefined;
type ViewMode = "month" | "week" | "agenda";
type Translate = (text: string, values?: Record<string, string | number>) => string;

function localTime(value: string, timeZone = "Asia/Jakarta"): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat(intlLocale(), { dateStyle: "medium", timeStyle: "short", timeZone }).format(date);
  } catch {
    return date.toLocaleString(intlLocale());
  }
}

function conflictNote(conflict: Conflict, t: Translate): ReactNode {
  if (!conflict) return null;
  const text = conflict.kind === "duplicate_topic"
    ? t("Judul sudah ada, jadwal akan menolaknya: {detail}", { detail: conflict.detail })
    : t("Selesai tanpa membuat permintaan: {detail}", { detail: conflict.detail });
  return <small className="block muted">{text}</small>;
}

function Status({ status }: { status: string | null | undefined }) {
  const t = useT();
  return status ? <span className={`badge ${editorialTone(status)}`}>{editorialLabel(status)}</span> : <span className="muted">{t("Belum ada Video")}</span>;
}

const videoLink = (id: string) => <a href={`#/studio/${encodeURIComponent(id)}`}>{id}</a>;
const revision = (number: number | null | undefined, t: Translate) =>
  number ? <small className="block muted">{t("Revisi {revision}", { revision: number })}</small> : null;
const none = <span className="muted">—</span>;

function eventsTab(data: Calendar, anchor: Date, mode: ViewMode, t: Translate) {
  const from = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth(), 1) : new Date(anchor);
  const to = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth() + 1, 1) : new Date(anchor.getTime() + (mode === "week" ? 7 : 30) * 86_400_000);
  if (mode === "week") from.setDate(from.getDate() - from.getDay());
  const rows = [
    ...(data.upcoming ?? []).map((item) => ({ at: item.fires_at, label: item.planned_topic ?? t("belum ditentukan"), kind: t("Terjadwal"), note: conflictNote(item.conflict, t), key: `u-${item.schedule_key}-${item.slot}` })),
    ...(data.fired ?? []).map((item) => ({ at: item.fires_at, label: item.title ?? item.schedule_key, kind: taskStatusLabel(item.task_status), note: null, key: `f-${item.schedule_key}-${item.slot}` })),
    ...(data.manual_actuals ?? []).map((item) => ({ at: item.created_at, label: item.title ?? item.request_id, kind: t("Manual · aktual"), note: null, key: `m-${item.request_id}` })),
    ...(data.publications ?? []).map((item) => ({ at: item.published_at, label: item.video_id, kind: t("Terbit"), note: null, key: `p-${item.publication_id}` })),
  ].filter((item) => { const date = new Date(item.at); return date >= from && date < to; });
  return {
    columns: [{ key: "when", label: t("Kapan"), time: true }, { key: "kind", label: t("Kejadian") }, { key: "detail", label: t("Detail") }],
    rows: rows.map((item) => ({ key: item.key, cells: [localTime(item.at), item.kind, <>{item.label}{item.note}</>], values: [item.at, item.kind, item.label], also: localTime(item.at) })),
    first: { key: "when", order: "asc" as const },
    empty: t("Tidak ada kegiatan di periode ini."),
    cut: data.truncated ?? [],
  };
}

function schedulesTab(data: Calendar, t: Translate) {
  return {
    columns: [{ key: "name", label: t("Nama") }, { key: "cron", label: t("Cron") }, { key: "mode", label: t("Mode") }, { key: "state", label: t("Keadaan") }, { key: "topic", label: t("Topik") }, { key: "next", label: t("Berikutnya"), time: true }],
    rows: data.schedules.map((item) => {
      const state = [item.archived_at ? t("Diarsipkan") : item.active ? t("Aktif") : t("Tidak aktif"), item.shadow ? "shadow" : ""].filter(Boolean).join(" · ");
      const topic = item.planned_topic ?? t("topik dipilih saat jadwal berjalan");
      const name = item.display_name ?? item.schedule_key;
      const next = item.next_fire_at ? localTime(item.next_fire_at, item.timezone) : "";
      return {
        key: item.schedule_key,
        cells: [<strong>{name}</strong>, <><code translate="no">{item.cron}</code><small className="block muted">{item.timezone}</small></>, modeLabel(item.mode), state, item.planned_topic ? <em>{topic}</em> : <span className="muted">{topic}</span>, next || none],
        values: [name, item.cron, modeLabel(item.mode), state, topic, item.next_fire_at ?? ""],
        also: `${item.schedule_key} ${item.timezone} ${next}`,
      };
    }),
    first: { key: "next", order: "asc" as const },
    empty: t("Belum ada jadwal."),
    cut: [],
  };
}

function firedTab(data: Calendar, t: Translate) {
  return {
    columns: [{ key: "when", label: t("Kapan"), time: true }, { key: "schedule", label: t("Jadwal") }, { key: "topic", label: t("Topik") }, { key: "result", label: t("Hasil") }, { key: "status", label: t("Status produksi") }, { key: "video", label: t("Video") }],
    rows: data.fired.map((item: Fired) => ({
      key: `${item.schedule_key}/${item.slot}`,
      cells: [
        <>{localTime(item.fires_at, item.timezone)}{item.kind === "manual" ? <small className="block muted">{t("dijalankan manual")}</small> : null}</>,
        <code translate="no">{item.schedule_key}</code>,
        <>{item.title ?? <span className="muted">{t("belum ditentukan")}</span>}{conflictNote(item.conflict, t)}</>,
        <>{taskStatusLabel(item.task_status)}{item.hold_reason ? <small className="block muted">{item.hold_reason}</small> : null}</>,
        <><Status status={item.editorial_status} />{revision(item.video_revision, t)}</>,
        item.video_id ? videoLink(item.video_id) : item.request_id ? <span className="muted">{t("permintaan dibuat, Video belum ada")}</span> : none,
      ],
      values: [item.fires_at, item.schedule_key, item.title ?? "", taskStatusLabel(item.task_status), item.editorial_status ? editorialLabel(item.editorial_status) : "", item.video_id ?? ""],
      also: `${localTime(item.fires_at, item.timezone)} ${item.hold_reason ?? ""}`,
    })),
    first: { key: "when", order: "desc" as const },
    empty: t("Belum ada kejadian di rentang ini."),
    cut: (data.truncated ?? []).filter((name) => name === "fired"),
  };
}

function manualTab(data: Calendar, t: Translate) {
  return {
    columns: [{ key: "when", label: t("Waktu dibuat"), time: true }, { key: "request", label: t("Permintaan") }, { key: "language", label: t("Bahasa dan format") }, { key: "status", label: t("Status produksi") }, { key: "video", label: t("Video") }],
    rows: data.manual_actuals.map((item: ManualActual) => {
      const language = [item.request_language, item.format].filter(Boolean).join(" · ");
      return {
        key: item.request_id,
        cells: [
          <>{localTime(item.created_at)}<small className="block muted">{t("Manual · aktual")}</small></>,
          <>{item.title ?? item.request_id}<small className="block muted">{item.task_status ? taskStatusLabel(item.task_status) : item.status}</small></>,
          language,
          item.task_status === "hold"
            ? <><span className="badge warn">{taskStatusLabel(item.task_status)}</span>{item.hold_reason ? <small className="block muted">{item.hold_reason}</small> : null}</>
            : <><Status status={item.editorial_status} />{revision(item.video_revision, t)}</>,
          item.video_id ? videoLink(item.video_id) : <span className="muted">{t("Belum ada Video")}</span>,
        ],
        values: [item.created_at, item.title ?? item.request_id, language, item.task_status === "hold" ? taskStatusLabel(item.task_status) : item.editorial_status ? editorialLabel(item.editorial_status) : "", item.video_id ?? ""],
        also: `${localTime(item.created_at)} ${item.task_status ? taskStatusLabel(item.task_status) : item.status}`,
      };
    }),
    first: { key: "when", order: "desc" as const },
    empty: t("Belum ada permintaan manual dalam rentang ini."),
    cut: (data.truncated ?? []).filter((name) => name === "manual_actuals"),
  };
}

function publicationsTab(data: Calendar, t: Translate) {
  return {
    columns: [{ key: "when", label: t("Waktu terbit"), time: true }, { key: "video", label: t("Video") }, { key: "destination", label: t("Tujuan") }, { key: "link", label: t("Tautan") }],
    rows: data.publications.map((item: Publication) => ({
      key: item.publication_id,
      cells: [localTime(item.published_at), videoLink(item.video_id), item.destination, item.remote_url ? <a href={item.remote_url} target="_blank" rel="noreferrer">{t("Buka publikasi")}</a> : none],
      values: [item.published_at, item.video_id, item.destination, item.remote_url ?? ""],
      also: localTime(item.published_at),
    })),
    first: { key: "when", order: "desc" as const },
    empty: t("Belum ada publikasi dalam rentang ini."),
    cut: (data.truncated ?? []).filter((name) => name === "publications"),
  };
}

const TABS = [
  { key: "kalender", view: "calendar_events", label: "Kalender", note: "Semua kejadian pada periode ini: jadwal, hasil, permintaan manual, dan publikasi.", build: eventsTab },
  { key: "jadwal", view: "calendar_schedules", label: "Jadwal", note: "Pola cron, zona waktu, topik tetap, dan jalan berikutnya.", build: (data: Calendar, _a: Date, _m: ViewMode, t: Translate) => schedulesTab(data, t) },
  { key: "berjalan", view: "calendar_fired", label: "Sudah berjalan", note: "Apa yang benar-benar dijalankan jadwal, termasuk hasil dan benturannya.", build: (data: Calendar, _a: Date, _m: ViewMode, t: Translate) => firedTab(data, t) },
  { key: "manual", view: "calendar_manual", label: "Permintaan manual", note: "Permintaan manual ditampilkan pada waktu dibuat, bukan sebagai jadwal rencana.", build: (data: Calendar, _a: Date, _m: ViewMode, t: Translate) => manualTab(data, t) },
  { key: "publikasi", view: "calendar_publications", label: "Publikasi", note: "Waktu terbit berasal dari catatan publikasi aktual.", build: (data: Calendar, _a: Date, _m: ViewMode, t: Translate) => publicationsTab(data, t) },
] as const;

function CalendarTabs({ data, anchor, mode }: { data: Calendar; anchor: Date; mode: ViewMode }) {
  const t = useT();
  const base = useId();
  const [query, setQuery] = useHashQuery();
  const open = TABS.find((tab) => tab.key === query.get("tab")) ?? TABS[2];
  const built = TABS.map((tab) => ({ ...tab, ...tab.build(data, anchor, mode, t) }));
  const shown = built[TABS.indexOf(open)];
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = TABS[(index + step + TABS.length) % TABS.length].key;
    setQuery({ tab: next });
    document.getElementById(`${base}-${next}`)?.focus();
  };
  return (
    <section className="panel tabs calendar-tabs">
      <div role="tablist" aria-label={t("Isi kalender")}>
        {built.map((tab, index) => (
          <button
            key={tab.key}
            id={`${base}-${tab.key}`}
            type="button"
            role="tab"
            aria-selected={tab.key === open.key}
            aria-controls={`${base}-panel`}
            tabIndex={tab.key === open.key ? 0 : -1}
            onClick={() => setQuery({ tab: tab.key })}
            onKeyDown={(event) => move(event, index)}
          >
            {t(tab.label)} <span className="badge plain">{tab.rows.length}</span>
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${base}-panel`} aria-labelledby={`${base}-${open.key}`}>
        <p className="muted">{t(shown.note)}</p>
        {shown.cut.length > 0 && (
          <p className="text-warn font-bold" role="status">
            {t("Daftar ini dipotong di {limit} baris. Persempit periodenya untuk melihat sisanya.", { limit: data.occurrence_limit })}
          </p>
        )}
        <CalendarTable key={open.key} id={open.view} name={t(open.label)} columns={shown.columns} rows={shown.rows} first={shown.first} empty={shown.empty} />
      </div>
    </section>
  );
}

export function StudioCalendar() {
  const t = useT();
  const ids = [useId(), useId()];
  const [query, setQuery] = useHashQuery();
  const [opened, setOpened] = useState<boolean>();
  // A link that filters opens the filters, so what narrows the page is in sight.
  const active = ["schedule", "category", "language", "format", "status", "profile"].filter((name) => query.get(name)).length;
  const filtersOpen = opened ?? active > 0;
  const rawMode = query.get("view");
  const mode: ViewMode = rawMode === "week" || rawMode === "agenda" ? rawMode : "month";
  const parsedAnchor = new Date(query.get("date") ?? new Date().toISOString());
  const anchor = Number.isNaN(parsedAnchor.getTime()) ? new Date() : parsedAnchor;
  const start = mode === "month" ? new Date(anchor.getFullYear(), anchor.getMonth(), 1) : new Date(anchor);
  if (mode === "week") start.setDate(start.getDate() - start.getDay());
  else if (mode === "agenda") start.setHours(0, 0, 0, 0);
  const end = mode === "month" ? new Date(start.getFullYear(), start.getMonth() + 1, 1) : new Date(start.getTime() + (mode === "week" ? 7 : 30) * 86_400_000);
  const fromTime = start.toISOString();
  const day = (date: Date) => date.toLocaleDateString(intlLocale(), { dateStyle: "medium" });
  const range = `${day(start)} – ${day(new Date(end.getTime() - 1))}`;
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
    <section className="panel" aria-label={t("Rentang waktu")}>
      <div className="filter" role="group" aria-label={t("Navigasi kalender")}>
        <Button variant="outline" onClick={() => shift(-1)}><Icon name="collapse" size={16} /><span className="visually-hidden">{t("Periode sebelumnya")}</span></Button>
        <strong>{range}</strong>
        <Button variant="outline" onClick={() => shift(1)}><Icon name="expand" size={16} /><span className="visually-hidden">{t("Periode berikutnya")}</span></Button>
        <Button variant="outline" onClick={() => setQuery({ date: new Date().toISOString() })}>{t("Hari ini")}</Button>
        <NativeSelect aria-label={t("Tampilan kalender")} value={mode} onChange={(event) => setQuery({ view: event.target.value })}><option value="month">{t("Bulan")}</option><option value="week">{t("Minggu")}</option><option value="agenda">{t("Agenda")}</option></NativeSelect>
        <Button variant="outline" aria-expanded={filtersOpen} aria-controls={ids[1]} onClick={() => setOpened(!filtersOpen)}><Icon name="sliders" size={16} /> {active ? t("Filter ({count})", { count: active }) : t("Filter")}</Button>
        <Button variant="outline" asChild><a href="#/pengaturan/publikasi">{t("Kelola jadwal")}</a></Button>
      </div>
      <div className="filter" id={ids[1]} hidden={!filtersOpen}>
        <NativeSelect aria-label={t("Jadwal")} value={scheduleKey ?? ""} onChange={(event) => setQuery({ schedule: event.target.value })}><option value="">{t("Semua jadwal")}</option>{calendar.data?.schedules.map((item) => <option key={item.schedule_key} value={item.schedule_key}>{item.display_name ?? item.schedule_key}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Kategori")} value={category ?? ""} onChange={(event) => setQuery({ category: event.target.value })}><option value="">{t("Semua kategori")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.category).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Bahasa")} value={language ?? ""} onChange={(event) => setQuery({ language: event.target.value })}><option value="">{t("Semua bahasa")}</option>{[...new Set([...(calendar.data?.schedules.map((item) => item.language) ?? []), ...(calendar.data?.manual_actuals.map((item) => item.request_language) ?? [])].filter((value): value is string => Boolean(value)))].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Format")} value={videoFormat ?? ""} onChange={(event) => setQuery({ format: event.target.value })}><option value="">{t("Semua format")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.format).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Status produksi")} value={status ?? ""} onChange={(event) => setQuery({ status: event.target.value })}><option value="">{t("Semua status")}</option>{[...new Set([...(calendar.data?.fired.map((item) => item.editorial_status) ?? []), ...(calendar.data?.manual_actuals.map((item) => item.editorial_status) ?? [])].filter((value): value is string => Boolean(value)))].map((value) => <option key={value} value={value}>{editorialLabel(value)}</option>)}</NativeSelect>
        <NativeSelect aria-label={t("Profil")} value={profileKey ?? ""} onChange={(event) => setQuery({ profile: event.target.value })}><option value="">{t("Semua profil")}</option>{[...new Set(calendar.data?.schedules.map((item) => item.profile_key).filter((value): value is string => Boolean(value)) ?? [])].map((value) => <option key={value}>{value}</option>)}</NativeSelect>
      </div>
    </section>
    <Loaded resource={calendar} what={t("kalender")}>{(data) => <CalendarTabs data={data} anchor={anchor} mode={mode} />}</Loaded>
  </div>;
}
