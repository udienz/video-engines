import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useHashQuery, type Resource } from "../hooks";
import { Code, Failure, Pager, Panel, ReasonAction } from "../parts";
import { when } from "../format";
import {
  JOB_STATUS_LABEL,
  KIND_EFFECT,
  KIND_LABEL,
  gateText,
  jobTone,
  useOnce,
  type Job,
  type JobEvent,
  type Status,
} from "./api";
import { Facts, Refresh, VaBadge } from "./parts";
import { useAct } from "../useAct";

function JobEvents({ jobId }: { jobId: string }) {
  const events = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/work/jobs/{job_id}/events", {
            params: { path: { job_id: jobId } },
          }),
        ),
      [jobId],
    ),
  );
  return (
    <>
      {events.error && <Failure error={events.error} onRetry={events.reload} />}
      {events.data && events.data.length === 0 && <p className="muted m-0">Belum ada catatan untuk job ini.</p>}
      {events.data && events.data.length > 0 && (
        <ul className="va-events">
          {events.data.map((event: JobEvent, index) => (
            <li key={`${event.at}-${index}`}>
              {when(event.at)} · {event.actor} · {event.action}
              {event.reason ? ` · ${event.reason}` : ""}
              {Object.keys(event.detail ?? {}).length > 0 ? ` · ${JSON.stringify(event.detail)}` : ""}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function JobRow({ job, changed }: { job: Job; changed: () => void }) {
  const { busy, error, run } = useAct(changed);
  const [log, setLog] = useState(false);
  const act = (action: "pause" | "resume" | "retry") =>
    void run(() =>
      unwrap(
        api.POST(`/v1/owner/visual-assets/work/jobs/{job_id}/${action}`, {
          params: { path: { job_id: job.id } },
        }),
      ),
    );
  // The server says which actions this status allows, so a finished job offers neither pause nor
  // cancel and the page never shows a button the API would refuse.
  const may = (action: string) => (job.allowed_actions ?? []).includes(action);
  return (
    <li className="grid gap-1">
      <div className="va-row">
        <strong>{KIND_LABEL[job.kind] ?? job.kind}</strong>
        <VaBadge label={JOB_STATUS_LABEL[job.status] ?? job.status} tone={jobTone(job.status)} />
        <Code>{job.id.slice(0, 8)}</Code>
        {job.version_id && (
          <span className="muted">
            versi <Code>{job.version_id.slice(0, 8)}</Code>
          </span>
        )}
        <span className="spacer" />
        <span className="muted">dibuat {when(job.created_at)}</span>
      </div>
      {job.reason && <p className="muted m-0">Alasan: {job.reason}</p>}
      <div className="va-row">
        <span className="muted">
          percobaan {job.attempts}
          {job.finished_at ? ` · selesai ${when(job.finished_at)}` : ` · berikutnya ${when(job.next_attempt_at)}`}
          {job.lease_expires_at ? ` · sewa sampai ${when(job.lease_expires_at)}` : ""}
        </span>
      </div>
      <div className="actions">
        {may("pause") && (
          <Button variant="outline" disabled={busy} onClick={() => act("pause")}>
            Jeda
          </Button>
        )}
        {may("resume") && (
          <Button variant="outline" disabled={busy} onClick={() => act("resume")}>
            Lanjutkan
          </Button>
        )}
        {may("retry") && (
          <Button variant="outline" disabled={busy} onClick={() => act("retry")}>
            Ulangi
          </Button>
        )}
        {may("cancel") && (
          <ReasonAction
            label="Batalkan"
            subject={`job ${job.id.slice(0, 8)}`}
            required
            run={(reason) =>
              unwrap(
                api.POST("/v1/owner/visual-assets/work/jobs/{job_id}/cancel", {
                  params: { path: { job_id: job.id } },
                  body: { reason },
                }),
              )
            }
            done={changed}
          />
        )}
        <Button variant="outline" onClick={() => setLog((value) => !value)} aria-expanded={log}>
          {log ? "Sembunyikan log" : "Log job"}
        </Button>
      </div>
      {error && <Failure error={error} onRetry={changed} />}
      {log && <JobEvents jobId={job.id} />}
    </li>
  );
}

export function Queue({ status }: { status: Resource<Status> }) {
  const [query, setQuery] = useHashQuery();
  const kind = query.get("kind") ?? "";
  const state = query.get("status") ?? "";
  const cursor = query.get("cursor") ?? undefined;
  const jobs = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/work/jobs", {
            params: {
              query: {
                kind: (kind || undefined) as "preview" | undefined,
                status: (state || undefined) as "queued" | undefined,
                before: cursor,
                limit: 50,
              },
            },
          }),
        ),
      [kind, state, cursor],
    ),
  );
  const data = status.data;
  const [gateTextValue, gateTone] = data ? gateText(data.gate) : ["Memeriksa…", "plain"];

  return (
    <div className="grid gap-3">
      <Panel
        icon="server"
        title="Resource gate"
        note="Pekerjaan visual hanya berjalan bila produksi sedang lengang dan status resource diketahui."
        link={{ href: "#/visual-assets/settings", label: "Detail batas" }}
      >
        <div className="va-row">
          <VaBadge label={gateTextValue} tone={gateTone} />
          <span className="muted">
            Koordinator {data ? (data.enabled ? "aktif" : "nonaktif") : "…"} · {data?.queue.waiting ?? 0} menunggu ·{" "}
            {data?.queue.running ?? 0} berjalan · {data?.queue.failed ?? 0} gagal
          </span>
        </div>
        {data && Object.keys(data.gate.detail ?? {}).length > 0 && (
          <Facts
            rows={Object.entries((data.gate.detail ?? {}) as Record<string, unknown>).map(([key, value]) => [
              key,
              <Code key={key}>{JSON.stringify(value)}</Code>,
            ])}
          />
        )}
      </Panel>

      <Panel
        icon="layers"
        title="Render Queue"
        note="Setiap job punya keadaan sendiri, bisa dijeda, dilanjutkan, diulang, atau dibatalkan."
      >
        <div className="filter">
          <label>
            <span className="sr-only">Jenis</span>
            <select value={kind} onChange={(event) => setQuery({ kind: event.target.value, cursor: undefined })}>
              <option value="">Semua jenis</option>
              {Object.entries(KIND_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="sr-only">Status</span>
            <select value={state} onChange={(event) => setQuery({ status: event.target.value, cursor: undefined })}>
              <option value="">Semua status</option>
              {Object.entries(JOB_STATUS_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <Refresh onRefresh={jobs.reload} />
        </div>
        {kind && KIND_EFFECT[kind] && <p className="muted">{KIND_EFFECT[kind]}</p>}
        {jobs.error && <Failure error={jobs.error} onRetry={jobs.reload} />}
        {jobs.data && jobs.data.items.length === 0 && (
          <p className="empty">Tidak ada job yang cocok. Pratinjau dan validasi membuat job saat dijalankan.</p>
        )}
        {jobs.data && jobs.data.items.length > 0 && (
          <ul className="va-list">
            {jobs.data.items.map((job) => (
              <JobRow key={job.id} job={job} changed={jobs.reload} />
            ))}
          </ul>
        )}
        {jobs.data && (
          <Pager
            cursor={cursor}
            next={jobs.data.next_before ?? null}
            onChange={(next) => setQuery({ cursor: next })}
          />
        )}
        {!jobs.data && !jobs.error && (
          <p className="loading" role="status">
            Memuat antrean…
          </p>
        )}
      </Panel>
    </div>
  );
}
