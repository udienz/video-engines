import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Schemas } from "../api/client";
import { ariaSort } from "./ariaSort";
import { aspect, recent } from "./format";
import { translate } from "./i18n";
import { Icon } from "./icons";
import { jobRef, nodeLabel, reasonLabel, stateLabel, stateTone } from "./labels";
import { SortButton } from "./tableView";
import type { View } from "./useView";

type Job = Schemas["InstanceSummary"];

function MenuLink({ href, children }: { href: string; children: string }) {
  return (
    <DropdownMenuItem asChild className="min-h-11 cursor-pointer text-sm text-foreground no-underline">
      <a href={href}>{children}</a>
    </DropdownMenuItem>
  );
}

/** Where a production stands. A percentage appears only when the worker reported one. */
export function Phase({ job }: { job: Job }) {
  const task = job.current_task;
  let tone = stateTone(job.state);
  let icon = "ring";
  let title = stateLabel(job.state);
  let detail: string | null = null;
  let percent: number | null = null;

  if (job.superseded) {
    [tone, icon, title, detail] = [
      "plain",
      "ring",
      translate("Digantikan"),
      translate("Revisi lebih baru aktif"),
    ];
  } else if (job.awaiting_review) {
    [tone, icon, title, detail] = ["busy", "shield", "QC", translate("Menunggu tinjauan")];
  } else if (task?.state === "HOLD") {
    [tone, icon, title] = ["warn", "pause", stateLabel("HOLD")];
    detail = reasonLabel(task.state_reason_code);
  } else if (job.state === "SUCCEEDED") {
    icon = "check";
  } else if (task && job.state !== "CANCELLED") {
    tone = stateTone(task.state);
    icon = tone === "busy" ? "spinner" : "ring";
    title = nodeLabel(task.node_id);
    percent = task.progress_percent;
    detail =
      task.state === "RUNNING" ? (task.phase ?? translate("Fase belum dilaporkan")) : stateLabel(task.state);
  }

  return (
    <div className={`phase ${tone}`}>
      <Icon name={icon} size={18} />
      <span className="phase-title">{title}</span>
      {typeof percent === "number" ? (
        <span className="phase-progress">
          <progress max={100} value={percent} aria-label={translate("Progres {task}", { task: title })} />
          <span>{Math.round(percent)}%</span>
        </span>
      ) : (
        detail && <span className="phase-detail">{detail}</span>
      )}
    </div>
  );
}

export function JobsTable({
  jobs,
  empty,
  hidden = new Set(),
  view,
}: {
  jobs: Job[];
  empty: string;
  hidden?: Set<string>;
  /** Given by the full list, whose headers sort it; a short preview stays as it is. */
  view?: View;
}) {
  if (jobs.length === 0) return <p className="empty">{empty}</p>;
  return (
    <div className="scroll" role="region" aria-label={translate("Daftar job")} tabIndex={0}>
      <table className="jobs">
        <caption className="visually-hidden">{translate("Daftar job")}</caption>
        <thead>
          <tr>
            {(
              [
                ["", "title", translate("Judul Job")],
                ["workflow", "workflow", translate("Alur kerja / Rasio")],
                ["phase", "state", translate("Fase Produksi")],
                ["updated", "updated", translate("Update Terakhir")],
              ] as const
            ).map(([column, sort, label]) =>
              hidden.has(column) ? null : (
                <th key={sort} scope="col" aria-sort={view && ariaSort(view, sort)}>
                  {view ? <SortButton view={view} sort={sort} label={label} /> : label}
                </th>
              ),
            )}
            <th scope="col">
              <span className="visually-hidden">{translate("Menu")}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => (
            <tr key={job.id}>
              <td>
                <div className="job-title">
                  <span className="job-icon">
                    <Icon name="play" size={14} />
                  </span>
                  <span>
                    <a href={`#/jobs/${job.id}`}>{job.title}</a>
                    <small>ID: {jobRef(job)}</small>
                  </span>
                </div>
              </td>
              {!hidden.has("workflow") && (
                <td>
                  <span className="format">
                    {job.workflow_name}
                    <small>{aspect(job.width, job.height)}</small>
                  </span>
                </td>
              )}
              {!hidden.has("phase") && (
                <td>
                  <Phase job={job} />
                </td>
              )}
              {!hidden.has("updated") && <td className="updated">{recent(job.updated_at)}</td>}
              <td>
                <DropdownMenu modal={false}>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="icon" aria-label={translate("Menu {title}", { title: job.title })}>
                      <Icon name="dots" size={18} />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <MenuLink href={`#/jobs/${job.id}`}>{translate("Lihat detail")}</MenuLink>
                    {job.current_task?.state === "HOLD" && (
                      <MenuLink href={`#/tasks/${job.current_task.id}`}>{translate("Lihat yang perlu tindakan")}</MenuLink>
                    )}
                    <MenuLink href={`#/graph/${job.id}`}>{translate("Grafik Task")}</MenuLink>
                    <MenuLink href={`#/audit/workflow_instance/${job.id}`}>Audit job</MenuLink>
                  </DropdownMenuContent>
                </DropdownMenu>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
