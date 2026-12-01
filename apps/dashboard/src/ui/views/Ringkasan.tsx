import { useCallback } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource, type Resource } from "../hooks";
import { Icon } from "../icons";
import { JobsTable } from "../JobsTable";
import { Loaded, Panel } from "../parts";
import { AttentionPanel } from "../panels/AttentionPanel";
import { AuditFeed } from "../panels/AuditFeed";
import { Pipeline } from "../panels/Pipeline";
import { WorkerList } from "../panels/WorkerList";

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
  tone: "teal" | "blue" | "amber" | "green";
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
  const held = useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/tasks", { params: { query: { state: "HOLD", limit: 3 } } })),
      [],
    ),
  );
  const reviews = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 25 } } })),
      [],
    ),
  );
  const workers = useResource(useCallback(() => unwrap(api.GET("/v1/owner/workers")), []));
  const counts = summary.data;
  const show = (value: number | undefined) => (value === undefined ? "–" : String(value));
  // Follow the production the owner is most likely to act on.
  const followed = jobs.data?.items.find((job) => job.awaiting_review) ?? jobs.data?.items[0];

  return (
    <>
      <ul className="kpis" aria-label="Ringkasan angka">
        <Kpi
          href="#/jobs"
          icon="layers"
          tone="teal"
          label="Job aktif"
          value={show(counts?.active_productions)}
        />
        <Kpi
          href="#/qc"
          icon="shield"
          tone="blue"
          label="Menunggu QC"
          value={show(counts?.awaiting_review)}
        />
        <Kpi
          href="#/jobs"
          icon="pause"
          tone="amber"
          label="HOLD"
          value={show(counts?.held_tasks)}
        />
        <Kpi
          href="#/workers"
          icon="server"
          tone="green"
          label="Worker online"
          value={counts ? `${counts.workers_online}/${counts.workers_total}` : "–"}
        />
      </ul>
      <div className="overview">
        <div className="overview-main">
          <Panel
            icon="clapper"
            title="Produksi berjalan"
            note="Daftar job aktif beserta fase produksi saat ini."
            link={{ href: "#/jobs", label: "Lihat semua Jobs" }}
          >
            <Loaded resource={jobs} what="job">
              {(page) => (
                <JobsTable
                  jobs={page.items}
                  empty="Belum ada job aktif. Paket editorial yang diterima akan memulai job."
                />
              )}
            </Loaded>
          </Panel>
          {followed && <Pipeline job={followed} reviews={reviews.data?.items ?? []} />}
        </div>
        <Panel icon="server" title="Workers" note="Status worker, heartbeat, dan sumber daya.">
          <Loaded resource={workers} what="worker">
            {(list) => <WorkerList workers={list.items} now={list.server_time} />}
          </Loaded>
        </Panel>
        <Loaded resource={held} what="task HOLD">
          {(page) => (
            <Loaded resource={reviews} what="antrean review">
              {(queue) => (
                <AttentionPanel
                  reviews={queue.items}
                  held={page.items}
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
        <AuditFeed />
      </div>
    </>
  );
}
