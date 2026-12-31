import { stateLabel } from "../labels";
import { useCallback } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { translate } from "../i18n";
import { useResource, type Resource } from "../hooks";
import { Icon } from "../icons";
import { JobsTable } from "../JobsTable";
import { StageList } from "../StageProgress";
import { Loaded, Panel } from "../parts";
import { waiting } from "../labels";
import { AttentionPanel } from "../panels/AttentionPanel";
import { AuditFeed } from "../panels/AuditFeed";
import { Pipeline } from "../panels/Pipeline";
import { SetupNotice } from "../panels/SetupNotice";
import { WorkerList } from "../panels/WorkerList";

type Tone = "quiet" | "teal" | "blue" | "amber" | "green";

/** How many standing items each count is. */
type Kind = "active" | "waiting" | "hold" | "workers";

/**
 * The colour follows the number, not the card: quiet at zero, a warning when something waits for
 * the owner. Colour here means "needs action", so it cannot be decoration.
 */
function toneOf(kind: Kind, count: number | undefined, healthy?: boolean): Tone {
  if (count === undefined) return "quiet";
  if (kind === "workers") return count > 0 && healthy ? "green" : "amber";
  if (count === 0) return "quiet";
  if (kind === "hold") return "amber";
  if (kind === "waiting") return "blue";
  return "teal";
}

function Kpi({
  href,
  icon,
  label,
  value,
  tone,
}: {
  href: string;
  icon: string;
  label: string;
  value: string;
  tone: Tone;
}) {
  return (
    <li>
      <a className={`kpi ${tone}`} href={href}>
        <span className="kpi-icon">
          <Icon name={icon} size={28} />
        </span>
        <span>
          <span className="kpi-label">{label}</span>
          <strong>{value}</strong>
        </span>
      </a>
    </li>
  );
}

/** The number the owner steers by: Videos that got ready without anyone stepping in. */
function ReadinessPanel() {
  const readiness = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/readiness")), []),
  );
  return (
    <Panel
      icon="shield"
      title={translate("Siap terbit tanpa campur tangan")}
      note={translate("Video yang dibuat dalam {days} hari terakhir, termasuk yang masih dikerjakan.", {
        days: readiness.data?.days ?? 30,
      })}
      link={{ href: "#/studio", label: translate("Buka Studio") }}
    >
      <Loaded resource={readiness} what={translate("angka siap terbit")}>
        {(data) =>
          data.videos === 0 ? (
            <p className="empty">{translate("Belum ada video. Angka muncul setelah video pertama dibuat.")}</p>
          ) : (
            <>
              <p className="readiness">
                <strong>{Math.round((100 * data.ready_without_help) / data.videos)}%</strong>
                <span>
                  {translate("{count} dari {total} video. Target {target}%.", {
                    count: data.ready_without_help,
                    total: data.videos,
                    target: data.target_percent,
                  })}
                </span>
              </p>
              <p className="muted">
                {translate("Siap terbit seluruhnya: {ready}. Sudah diunggah: {published}.", {
                  ready: data.ready,
                  published: data.published,
                })}
              </p>
            </>
          )
        }
      </Loaded>
    </Panel>
  );
}

export function Ringkasan({ summary }: { summary: Resource<Schemas["Summary"]> }) {
  const jobs = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/instances", { params: { query: { active: true, limit: 5 } } }),
        ),
      [],
    ),
  );
  const studio = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/in-progress")), []),
  );
  const held = useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/tasks", { params: { query: { state: "HOLD", limit: 3 } } })),
      [],
    ),
  );
  const studioHeld = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/held-tasks")), []),
  );
  const reviews = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 25 } } })),
      [],
    ),
  );
  const workers = useResource(useCallback(() => unwrap(api.GET("/v1/owner/workers")), []));
  const setup = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/setup")), []));
  const counts = summary.data;
  const show = (value: number | undefined) => (value === undefined ? "–" : String(value));
  // Follow the production the owner is most likely to act on.
  const followed = jobs.data?.items.find((job) => job.awaiting_review) ?? jobs.data?.items[0];
  // The decision the owner came for sits first, and an empty panel is not shown (A1).
  const studioHolds = studioHeld.data?.items ?? [];
  const studioHoldTotal = studioHeld.data?.total ?? 0;
  const standing =
    (reviews.data?.items.some(waiting) ?? false) || (held.data?.items.length ?? 0) > 0 || studioHoldTotal > 0;
  const holdTotal = counts && counts.held_tasks + studioHoldTotal;

  return (
    <>
      {standing && (
        <Loaded resource={held} what={translate("task tertahan")}>
          {(page) => (
            <Loaded resource={reviews} what={translate("antrean review")}>
              {(queue) => (
                <AttentionPanel
                  reviews={queue.items}
                  held={page.items}
                  studioHeld={studioHolds.slice(0, 3)}
                  done={() => {
                    held.reload();
                    jobs.reload();
                    summary.reload();
                  }}
                />
              )}
            </Loaded>
          )}
        </Loaded>
      )}
      <SetupNotice setup={setup.data} />
      <ul className="kpis" aria-label={translate("Ringkasan angka")}>
        <Kpi
          href="#/jobs"
          icon="layers"
          tone={toneOf("active", counts?.active_productions)}
          label={translate("Job aktif")}
          value={show(counts?.active_productions)}
        />
        <Kpi
          href="#/qc"
          icon="shield"
          tone={toneOf("waiting", counts?.awaiting_review)}
          label={translate("Menunggu QC")}
          value={show(counts?.awaiting_review)}
        />
        <Kpi
          href={counts?.held_tasks === 0 && studioHoldTotal > 0 ? "#/studio" : "#/jobs"}
          icon="pause"
          tone={toneOf("hold", holdTotal)}
          label={stateLabel("HOLD")}
          value={show(holdTotal)}
        />
        <Kpi
          href="#/workers"
          icon="server"
          tone={toneOf(
            "workers",
            counts?.workers_online,
            counts !== undefined && counts.workers_online === counts.workers_total,
          )}
          label={translate("Worker online")}
          value={counts ? `${counts.workers_online}/${counts.workers_total}` : "–"}
        />
      </ul>
      <div className="overview">
        <div className="overview-main">
          {(studio.error || (studio.data?.items.length ?? 0) > 0) && (
            <Panel
              icon="play"
              title={translate("Sedang disiapkan di Studio")}
              note={translate("Video yang belum menjadi job produksi.")}
              link={{ href: "#/studio", label: translate("Buka Studio") }}
            >
              <Loaded resource={studio} what={translate("video Studio")}>
                {(data) => <StageList items={data.items} />}
              </Loaded>
            </Panel>
          )}
          <Panel
            icon="clapper"
            title={translate("Produksi berjalan")}
            note={translate("Daftar job aktif beserta fase produksi saat ini.")}
            link={{ href: "#/jobs", label: translate("Lihat semua Jobs") }}
          >
            <Loaded resource={jobs} what={translate("job")}>
              {(page) => (
                <JobsTable
                  jobs={page.items}
                  empty={translate("Belum ada job aktif. Paket editorial yang diterima akan memulai job.")}
                />
              )}
            </Loaded>
          </Panel>
          {followed && <Pipeline job={followed} reviews={reviews.data?.items ?? []} />}
        </div>
        <Panel icon="server" title="Workers" note={translate("Status worker, heartbeat, dan sumber daya.")}>
          <Loaded resource={workers} what={translate("worker")}>
            {(list) => <WorkerList workers={list.items} now={list.server_time} />}
          </Loaded>
        </Panel>
        <ReadinessPanel />
        <AuditFeed />
      </div>
    </>
  );
}
