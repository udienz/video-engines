import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Schemas } from "../api/client";
import { aspect, recent } from "./format";
import { Icon } from "./icons";
import { jobRef, nodeLabel, reasonLabel, stateLabel, stateTone } from "./labels";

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

  if (job.awaiting_review) {
    [tone, icon, title, detail] = ["busy", "shield", "QC", "Menunggu tinjauan"];
  } else if (task?.state === "HOLD") {
    [tone, icon, title] = ["warn", "pause", "HOLD"];
    detail = reasonLabel(task.state_reason_code);
  } else if (job.state === "SUCCEEDED") {
    icon = "check";
  } else if (task && job.state !== "CANCELLED") {
    tone = stateTone(task.state);
    icon = tone === "busy" ? "spinner" : "ring";
    title = nodeLabel(task.node_id);
    percent = task.progress_percent;
    detail =
      task.state === "RUNNING" ? (task.phase ?? "Fase belum dilaporkan") : stateLabel(task.state);
  }

  return (
    <div className={`phase ${tone}`}>
      <Icon name={icon} size={18} />
      <span className="phase-title">{title}</span>
      {typeof percent === "number" ? (
        <span className="phase-progress">
          <progress max={100} value={percent} aria-label={`Progres ${title}`} />
          <span>{Math.round(percent)}%</span>
        </span>
      ) : (
        detail && <span className="phase-detail">{detail}</span>
      )}
    </div>
  );
}

export function JobsTable({ jobs, empty }: { jobs: Job[]; empty: string }) {
  if (jobs.length === 0) return <p className="empty">{empty}</p>;
  return (
    <div className="scroll" role="region" aria-label="Daftar job" tabIndex={0}>
      <table className="jobs">
        <caption className="visually-hidden">Daftar job</caption>
        <thead>
          <tr>
            <th scope="col">Judul Job</th>
            <th scope="col">Format / Rasio</th>
            <th scope="col">Fase Produksi</th>
            <th scope="col">Update Terakhir</th>
            <th scope="col">
              <span className="visually-hidden">Menu</span>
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
              <td>
                <span className="format">
                  {job.workflow_name}
                  <small>{aspect(job.width, job.height)}</small>
                </span>
              </td>
              <td>
                <Phase job={job} />
              </td>
              <td className="updated">{recent(job.updated_at)}</td>
              <td>
                <DropdownMenu modal={false}>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="icon" aria-label={`Menu ${job.title}`}>
                      <Icon name="dots" size={18} />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <MenuLink href={`#/jobs/${job.id}`}>Lihat detail</MenuLink>
                    {job.current_task?.state === "HOLD" && (
                      <MenuLink href={`#/tasks/${job.current_task.id}`}>Tangani HOLD</MenuLink>
                    )}
                    <MenuLink href={`#/graph/${job.id}`}>Task Graph</MenuLink>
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
