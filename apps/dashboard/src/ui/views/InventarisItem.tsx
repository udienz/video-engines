import { useCallback } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { editorialLabel, eventKindLabel, reasonLabel, sourceLabel } from "../labels";
import { Loaded, Panel } from "../parts";
import { EditorialBadge, EngineBadge } from "./Inventaris";

type Event = Schemas["TimelineEvent"];

const LATE_AFTER_MS = 5 * 60_000;
const isLate = (event: Event) =>
  event.late || Date.parse(event.recorded_at) - Date.parse(event.occurred_at) > LATE_AFTER_MS;

/** Only https links leave the dashboard: a URL from a producer is data, not a trusted target. */
const safeUrl = (url: string | null) => (url?.startsWith("https://") ? url : null);

const text = (value: unknown) => (typeof value === "string" ? value : null);

/** One line of what the event says, from the fields each kind carries. */
function summary(event: Event): string | null {
  const d = event.detail;
  switch (event.kind) {
    case "editorial.status_changed": {
      const from = text(d.from_status);
      const to = text(d.to_status);
      return to ? `${from ? editorialLabel(from) : "Belum ada status"} → ${editorialLabel(to)}` : null;
    }
    case "render.attempt_started":
      return `Percobaan ke-${String(d.attempt_number ?? "?")}`;
    case "render.attempt_finished": {
      const code = text(d.failure_reason_code);
      return `Percobaan ke-${String(d.attempt_number ?? "?")}, ${text(d.state) ?? "?"}${code ? `, ${reasonLabel(code)}` : ""}`;
    }
    case "qc.completed":
      return `Hasil ${text(d.verdict) ?? "?"}, pemeriksa ${text(d.checker) ?? "?"}`;
    case "approval.decided":
      return `${text(d.decision) ?? "?"} untuk ${text(d.destination) ?? "?"}`;
    case "publication.handoff":
      return text(d.destination) && `Tujuan ${text(d.destination)}`;
    case "publication.retry_wait":
    case "publication.failed": {
      const code = text(d.error_code);
      return code && reasonLabel(code);
    }
    default:
      return null;
  }
}

function Entry({ event }: { event: Event }) {
  const url = safeUrl(event.url);
  const note = summary(event);
  return (
    <li className="timeline-event">
      <p className="timeline-head">
        <strong>{eventKindLabel(event.kind)}</strong>
        <span className="badge plain">{sourceLabel(event.source)}</span>
        {isLate(event) && <span className="badge warn">dicatat susulan</span>}
        {event.approximate && <span className="badge plain">perkiraan</span>}
      </p>
      {note && <p>{note}</p>}
      <p className="timeline-times">
        <span>Terjadi {when(event.occurred_at)}</span>
        <span>Dicatat {when(event.recorded_at)}</span>
      </p>
      {(event.job_id || event.artifact_id || url) && (
        <p className="timeline-links">
          {event.job_id && <a href={`#/jobs/${event.job_id}`}>Lihat job</a>}
          {event.artifact_id && <a href={`#/audit/artifact/${event.artifact_id}`}>Audit artefak</a>}
          {url && (
            <a href={url} target="_blank" rel="noopener noreferrer">
              Buka video terbit
            </a>
          )}
        </p>
      )}
    </li>
  );
}

export function InventarisItem({ packageId, revision }: { packageId: string; revision: string }) {
  const detail = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/inventory/{package_id}/{revision}", {
            params: { path: { package_id: packageId, revision } },
          }),
        ),
      [packageId, revision],
    ),
  );

  return (
    <Loaded resource={detail} what="paket">
      {({ item, timeline }) => {
        const repository = item.repository as Record<string, string | null> | null;
        const video = safeUrl(item.published_url);
        return (
          <>
            <Panel
              icon="inbox"
              title={item.title ?? item.package_id}
              note={`ID: ${item.package_id}, revisi ${item.package_revision}`}
              link={{ href: "#/inventaris", label: "Semua paket" }}
            >
              <p>Otoritas status editorial: Video Editorial</p>
              <dl className="facts">
                <dt>Status editorial</dt>
                <dd>
                  <EditorialBadge status={item.editorial_status} />
                </dd>
                <dt>Status engine</dt>
                <dd>
                  <EngineBadge engine={item.engine} />
                  {item.engine?.stage && <small className="block">Tahap: {item.engine.stage}</small>}
                </dd>
                <dt>Terbit</dt>
                <dd>
                  {item.published_at ? when(item.published_at) : "Belum terbit"}
                  {video && (
                    <>
                      {" "}
                      <a href={video} target="_blank" rel="noopener noreferrer">
                        Buka video terbit
                      </a>
                    </>
                  )}
                </dd>
                <dt>Pertama dilihat oleh</dt>
                <dd>{sourceLabel(item.first_seen_by)}</dd>
                <dt>Sinkronisasi Video Editorial</dt>
                <dd>{item.editorial_synced_at ? when(item.editorial_synced_at) : "Belum pernah"}</dd>
                <dt>Sinkronisasi Git Repository</dt>
                <dd>{item.repository_synced_at ? when(item.repository_synced_at) : "Belum pernah"}</dd>
                {repository && (
                  <>
                    <dt>Repositori</dt>
                    <dd>{repository.url}</dd>
                    <dt>Path</dt>
                    <dd>{repository.path}</dd>
                    {repository.branch && (
                      <>
                        <dt>Branch</dt>
                        <dd>{repository.branch}</dd>
                      </>
                    )}
                    {repository.commit && (
                      <>
                        <dt>Commit</dt>
                        <dd>{repository.commit}</dd>
                      </>
                    )}
                  </>
                )}
                {item.workflow_instance_id && (
                  <>
                    <dt>Job</dt>
                    <dd>
                      <a href={`#/jobs/${item.workflow_instance_id}`}>Lihat job</a>
                    </dd>
                  </>
                )}
              </dl>
            </Panel>
            <Panel
              icon="list"
              title="Riwayat"
              note="Kejadian dari producer dan dari catatan engine, urut menurut waktu terjadi."
            >
              {timeline.length === 0 ? (
                <p className="empty">
                  Belum ada kejadian. Riwayat terisi setelah producer melaporkan event atau engine
                  menerima paket ini.
                </p>
              ) : (
                <ol className="timeline" aria-label="Riwayat">
                  {timeline.map((event) => (
                    <Entry key={event.id} event={event} />
                  ))}
                </ol>
              )}
            </Panel>
          </>
        );
      }}
    </Loaded>
  );
}
