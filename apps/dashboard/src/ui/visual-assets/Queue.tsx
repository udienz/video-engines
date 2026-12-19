import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useHashQuery, type Resource } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Pager, Panel, ReasonAction } from "../parts";
import { when } from "../format";
import {
  JOB_STATUS_LABEL,
  KIND_LABEL,
  gateText,
  jobStatusLabel,
  jobTone,
  kindEffect,
  kindLabel,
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
      {events.data && events.data.length === 0 && (
        <p className="muted m-0">{translate("Belum ada catatan untuk job ini.")}</p>
      )}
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
        <strong>{kindLabel(job.kind)}</strong>
        <VaBadge label={jobStatusLabel(job.status)} tone={jobTone(job.status)} />
        <Code>{job.id.slice(0, 8)}</Code>
        {job.version_id && (
          <span className="muted">
            {translate("versi")} <Code>{job.version_id.slice(0, 8)}</Code>
          </span>
        )}
        <span className="spacer" />
        <span className="muted">{translate("dibuat {when}", { when: when(job.created_at) })}</span>
      </div>
      {job.reason && <p className="muted m-0">{translate("Alasan: {reason}", { reason: job.reason })}</p>}
      <div className="va-row">
        <span className="muted">
          {translate("percobaan {count}", { count: job.attempts })}
          {job.finished_at
            ? translate(" · selesai {when}", { when: when(job.finished_at) })
            : translate(" · berikutnya {when}", { when: when(job.next_attempt_at) })}
          {job.lease_expires_at ? translate(" · sewa sampai {when}", { when: when(job.lease_expires_at) }) : ""}
        </span>
      </div>
      <div className="actions">
        {may("pause") && (
          <Button variant="outline" disabled={busy} onClick={() => act("pause")}>
            {translate("Jeda")}
          </Button>
        )}
        {may("resume") && (
          <Button variant="outline" disabled={busy} onClick={() => act("resume")}>
            {translate("Lanjutkan")}
          </Button>
        )}
        {may("retry") && (
          <Button variant="outline" disabled={busy} onClick={() => act("retry")}>
            {translate("Ulangi")}
          </Button>
        )}
        {may("cancel") && (
          <ReasonAction
            label={translate("Batalkan")}
            subject={translate("job {id}", { id: job.id.slice(0, 8) })}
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
          {log ? translate("Sembunyikan log") : translate("Log job")}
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
  const [gateTextValue, gateTone] = data
    ? gateText(data.gate)
    : [translate("Memeriksa…"), "plain"];

  return (
    <div className="grid gap-3">
      <Panel
        icon="server"
        title={translate("Resource gate")}
        note={translate(
          "Pekerjaan visual hanya berjalan bila produksi sedang lengang dan status resource diketahui.",
        )}
        link={{ href: "#/visual-assets/settings", label: translate("Detail batas") }}
      >
        <div className="va-row">
          <VaBadge label={gateTextValue} tone={gateTone} />
          <span className="muted">
            {translate("Koordinator {state} · {waiting} menunggu · {running} berjalan · {failed} gagal", {
              state: data ? (data.enabled ? translate("aktif") : translate("nonaktif")) : "…",
              waiting: data?.queue.waiting ?? 0,
              running: data?.queue.running ?? 0,
              failed: data?.queue.failed ?? 0,
            })}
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
        note={translate(
          "Setiap job punya keadaan sendiri, bisa dijeda, dilanjutkan, diulang, atau dibatalkan.",
        )}
      >
        <div className="filter">
          <label>
            <span className="sr-only">{translate("Jenis")}</span>
            <select value={kind} onChange={(event) => setQuery({ kind: event.target.value, cursor: undefined })}>
              <option value="">{translate("Semua jenis")}</option>
              {Object.entries(KIND_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {translate(label)}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="sr-only">{translate("Status")}</span>
            <select value={state} onChange={(event) => setQuery({ status: event.target.value, cursor: undefined })}>
              <option value="">{translate("Semua status")}</option>
              {Object.entries(JOB_STATUS_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {translate(label)}
                </option>
              ))}
            </select>
          </label>
          <Refresh onRefresh={jobs.reload} />
        </div>
        {kind && KIND_LABEL[kind] && <p className="muted">{kindEffect(kind)}</p>}
        {jobs.error && <Failure error={jobs.error} onRetry={jobs.reload} />}
        {jobs.data && jobs.data.items.length === 0 && (
          <p className="empty">
            {translate("Tidak ada job yang cocok. Pratinjau dan validasi membuat job saat dijalankan.")}
          </p>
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
            {translate("Memuat antrean…")}
          </p>
        )}
      </Panel>
    </div>
  );
}
