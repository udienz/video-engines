import { useCallback, useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { useHashQuery, useResource } from "../hooks";
import { useT } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Loaded, Table } from "../parts";
import { intlLocale } from "../preferences";
import { modeLabel, taskStatusLabel } from "../studioLabels";
import { SectionCard } from "./SectionCard";

type Calendar = Schemas["StudioCalendarView"];
type Occurrence = Schemas["CalendarOccurrence"];
type Fired = Schemas["CalendarFired"];
type Schedule = Schemas["CalendarSchedule"];
type Conflict = Schemas["CalendarConflict"] | null | undefined;

/** Windows the owner can look at. The API refuses anything outside 1–90 ahead and 1–365 back. */
const AHEAD = [7, 14, 30] as const;
const BEHIND = [7, 30, 90] as const;

const pick = (allowed: readonly number[], asked: string | null, fallback: number) => {
  const value = Number.parseInt(asked ?? "", 10);
  return allowed.includes(value) ? value : fallback;
};

/** An occurrence at the time its own schedule fires, in that schedule's zone. */
function localTime(value: string, timeZone: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat(intlLocale(), {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone,
    }).format(date);
  } catch {
    return date.toLocaleString(intlLocale());
  }
}

function conflictNote(
  conflict: Conflict,
  t: (text: string, values?: Record<string, string | number>) => string,
): ReactNode {
  if (!conflict) return null;
  // Both come straight from stored rows: the duplicate is what the scheduler
  // refused, the missing request is an occurrence that finished without one.
  const text =
    conflict.kind === "duplicate_topic"
      ? t("Judul sudah ada, jadwal akan menolaknya: {detail}", { detail: conflict.detail })
      : t("Selesai tanpa membuat permintaan: {detail}", { detail: conflict.detail });
  return <small className="block muted">{text}</small>;
}

function ScheduleLine({ item }: { item: Schedule }) {
  const t = useT();
  const notes = [t("mode"), modeLabel(item.mode)].join(" ");
  return (
    <p className="m-0">
      <strong>{item.display_name ?? item.schedule_key}</strong> <code translate="no">{item.cron}</code>{" "}
      <span className="muted">
        {item.timezone}, {notes}
        {item.active ? "" : t(", tidak aktif")}
        {item.shadow ? t(", shadow") : ""}
        {item.archived_at ? t(", diarsipkan") : ""}
      </span>{" "}
      <span className="muted">
        ·{" "}
        {item.planned_topic ? t("topik tetap") : t("topik dipilih saat jadwal berjalan")}
        {item.planned_topic ? (
          <>
            {" "}
            <em>{item.planned_topic}</em>
          </>
        ) : null}
      </span>
    </p>
  );
}

/** Occurrences the cron will reach inside the window, with their topic when one is fixed. */
function UpcomingRows({ items }: { items: Occurrence[] }) {
  const t = useT();
  return (
    <Table
      caption={t("Jadwal yang akan datang")}
      columns={[t("Kapan"), t("Jadwal"), t("Topik")]}
      empty={t("Tidak ada jadwal aktif dalam rentang ini.")}
      rows={items.map((item) => ({
        key: `${item.schedule_key}/${item.slot}`,
        cells: [
          localTime(item.fires_at, item.timezone),
          <code translate="no">{item.schedule_key}</code>,
          <>
            {item.planned_topic ?? <span className="muted">{t("belum ditentukan")}</span>}
            {conflictNote(item.conflict, t)}
          </>,
        ],
      }))}
    />
  );
}

/** What the scheduler already ran, and how far each occurrence's production got. */
function FiredRows({ items }: { items: Fired[] }) {
  const t = useT();
  return (
    <Table
      caption={t("Kejadian yang sudah berjalan")}
      columns={[t("Kapan"), t("Jadwal"), t("Topik"), t("Hasil"), t("Video")]}
      empty={t("Belum ada kejadian di rentang ini.")}
      rows={items.map((item) => ({
        key: `${item.schedule_key}/${item.slot}`,
        cells: [
          <>
            {localTime(item.fires_at, item.timezone)}
            {item.kind === "manual" ? (
              <small className="block muted">{t("dijalankan manual")}</small>
            ) : null}
          </>,
          <code translate="no">{item.schedule_key}</code>,
          item.title ?? <span className="muted">{t("belum ditentukan")}</span>,
          <>
            {taskStatusLabel(item.task_status)}
            {item.hold_reason ? <small className="block muted">{item.hold_reason}</small> : null}
            {conflictNote(item.conflict, t)}
          </>,
          item.video_id ? (
            <>
              <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>{item.video_id}</a>{" "}
              {item.editorial_status ? (
                <span className={`badge ${editorialTone(item.editorial_status)}`}>
                  {editorialLabel(item.editorial_status)}
                </span>
              ) : null}
            </>
          ) : item.request_id ? (
            <span className="muted">{t("permintaan dibuat, Video belum ada")}</span>
          ) : (
            <span className="muted">—</span>
          ),
        ],
      }))}
    />
  );
}

/**
 * Studio's content calendar. It holds no rows of its own: every line is read from the schedule
 * the owner already has and from the occurrences the scheduler actually ran.
 */
export function StudioCalendar() {
  const t = useT();
  const ids = [useId(), useId()];
  const [query, setQuery] = useHashQuery();
  const days = pick(AHEAD, query.get("days"), 7);
  const back = pick(BEHIND, query.get("back"), 30);
  const calendar = useResource<Calendar>(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/studio/calendar", {
            params: { query: { upcoming_days: days, history_days: back } },
          }),
        ),
      [days, back],
    ),
    // A calendar moves when a schedule fires, not every few seconds.
    false,
  );

  return (
    <div className="grid gap-3">
      <section className="panel" aria-labelledby={ids[0]}>
        <header className="panel-head">
          <div>
            <h2 id={ids[0]}>{t("Rentang waktu")}</h2>
            <p>
              {t(
                "Jadwal yang akan datang dan apa yang sudah berjalan. Topik yang belum dipilih jadwal ditandai belum ditentukan, bukan ditebak.",
              )}
            </p>
          </div>
        </header>
        <div className="filter">
          <label htmlFor={ids[1]}>{t("Lihat ke depan")}</label>
          <NativeSelect
            id={ids[1]}
            value={days}
            onChange={(event) => setQuery({ days: event.target.value })}
          >
            {AHEAD.map((span) => (
              <option key={span} value={span}>
                {t("{count} hari", { count: span })}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1] + "-back"}>{t("Lihat ke belakang")}</label>
          <NativeSelect
            id={ids[1] + "-back"}
            value={back}
            onChange={(event) => setQuery({ back: event.target.value })}
          >
            {BEHIND.map((span) => (
              <option key={span} value={span}>
                {t("{count} hari", { count: span })}
              </option>
            ))}
          </NativeSelect>
          <Button variant="outline" asChild>
            <a href="#/pengaturan/publikasi">{t("Kelola jadwal")}</a>
          </Button>
        </div>
      </section>

      <Loaded resource={calendar} what={t("kalender")}>
        {(data) => (
          <>
            <SectionCard
              icon="clock"
              title={t("Jadwal")}
              note={t("Pola cron, zona waktu, dan topik tetap bila ada.")}
            >
              {data.schedules.length === 0 ? (
                <p className="empty">{t("Belum ada jadwal.")}</p>
              ) : (
                <div className="grid gap-2">
                  {data.schedules.map((item) => (
                    <ScheduleLine key={item.schedule_key} item={item} />
                  ))}
                </div>
              )}
            </SectionCard>

            <SectionCard
              icon="play"
              title={t("Akan datang")}
              note={t("Dihitung dari cron tiap jadwal, dalam zona waktunya sendiri.")}
            >
              <UpcomingRows items={data.upcoming} />
            </SectionCard>

            <SectionCard
              icon="list"
              title={t("Sudah berjalan")}
              note={t("Apa yang benar-benar dijalankan jadwal, termasuk hasil dan benturannya.")}
            >
              <FiredRows items={data.fired} />
            </SectionCard>
          </>
        )}
      </Loaded>
    </div>
  );
}
