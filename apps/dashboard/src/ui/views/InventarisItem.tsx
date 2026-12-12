import { useCallback, useId, useRef, useState, type KeyboardEvent } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent, when } from "../format";
import { Icon } from "../icons";
import { useResource } from "../hooks";
import { artifactLabel, editorialLabel, eventKindLabel, reasonLabel, sourceLabel } from "../labels";
import { Loaded } from "../parts";
import { EditorialBadge, EngineBadge, PosisiBadge, SourceBadge } from "./Inventaris";
import { VideoNextStep } from "./NextStep";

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

/** A step that went wrong shows a warning mark; everything else that happened shows a check. */
function eventTone(event: Event): "good" | "warn" | "bad" {
  const d = event.detail;
  if (event.kind.endsWith(".failed")) return "bad";
  if (event.kind === "publication.retry_wait") return "warn";
  if (event.kind === "qc.completed" && text(d.verdict) === "FAIL") return "bad";
  if (event.kind === "approval.decided" && text(d.decision) === "REJECTED") return "bad";
  if (event.kind === "render.attempt_finished" && text(d.state) !== "SUCCEEDED") return "bad";
  return "good";
}

export function Entry({ event }: { event: Event }) {
  const url = safeUrl(event.url);
  const note = summary(event);
  const tone = eventTone(event);
  return (
    <li className="timeline-event">
      <span className={`timeline-mark ${tone}`}>
        <Icon name={tone === "good" ? "check" : "warning"} size={18} />
      </span>
      <div>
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
      </div>
    </li>
  );
}

const TABS = [
  ["riwayat", "Riwayat pekerjaan"],
  ["detail", "Detail & metadata"],
  ["tautan", "Tautan & artefak"],
] as const;
type TabKey = (typeof TABS)[number][0];

/** Tabs with arrow-key movement, as the ARIA pattern asks. Only the open panel is in the page. */
function Tabs({ panels }: { panels: Record<TabKey, React.ReactNode> }) {
  const [open, setOpen] = useState<TabKey>("riwayat");
  const base = useId();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = TABS[(index + step + TABS.length) % TABS.length][0];
    setOpen(next);
    refs.current[next]?.focus();
  };
  return (
    <div className="tabs">
      <div role="tablist" aria-label="Isi paket">
        {TABS.map(([key, label], index) => (
          <button
            key={key}
            ref={(node) => {
              refs.current[key] = node;
            }}
            id={`${base}-tab-${key}`}
            type="button"
            role="tab"
            aria-selected={open === key}
            aria-controls={`${base}-panel-${key}`}
            tabIndex={open === key ? 0 : -1}
            onClick={() => setOpen(key)}
            onKeyDown={(event) => move(event, index)}
          >
            {label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${base}-panel-${open}`} aria-labelledby={`${base}-tab-${open}`}>
        {panels[open]}
      </div>
    </div>
  );
}

/** One figure of the summary strip: the label and its value travel together as one grid cell. */
function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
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
        const repositoryUrl = safeUrl(repository?.url ?? null);
        const jobs = new Set([item.workflow_instance_id, ...timeline.map((e) => e.job_id)].filter(Boolean));
        const artifacts = new Set(timeline.map((e) => e.artifact_id).filter(Boolean));
        const riwayat = (
          <div className="split">
            <section className="panel" aria-labelledby="riwayat-title">
              <h3 id="riwayat-title">Riwayat pekerjaan</h3>
              <p className="muted">Kejadian dari producer dan dari catatan engine, urut menurut waktu terjadi.</p>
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
            </section>
            <div className="side">
              <section className="panel" aria-labelledby="ringkasan-title">
                <h3 id="ringkasan-title">Ringkasan</h3>
                <dl className="facts">
                  <Fact label="Sumber registrasi">{sourceLabel(item.first_seen_by)}</Fact>
                  <Fact label="Pertama terdaftar">{when(item.created_at)}</Fact>
                  <Fact label="Status editorial saat ini">
                    <EditorialBadge status={item.editorial_status} />
                  </Fact>
                  <Fact label="Status engine saat ini">
                    <EngineBadge engine={item.engine} />
                    {item.engine?.stage && <small className="block">Tahap: {item.engine.stage}</small>}
                  </Fact>
                  <Fact label="Waktu terbit">{item.published_at ? when(item.published_at) : "Belum terbit"}</Fact>
                  {video && (
                    <Fact label="Tautan video">
                      <a href={video} target="_blank" rel="noopener noreferrer">
                        Buka video terbit
                      </a>
                    </Fact>
                  )}
                </dl>
              </section>
              <section className="panel note" aria-labelledby="catatan-title">
                <h3 id="catatan-title">Catatan</h3>
                <p>Otoritas status editorial: Video Editorial</p>
                <p className="muted">
                  Riwayat ini gabungan dari peristiwa eksternal (inventaris) dan catatan operasional
                  Video Engines.
                </p>
              </section>
            </div>
          </div>
        );
        const detailTab = (
          <section className="panel" aria-labelledby="detail-title">
            <h3 id="detail-title">Detail & metadata</h3>
            <dl className="facts">
              <Fact label="Judul">{item.title ?? "Belum ada judul"}</Fact>
              <Fact label="Sinkronisasi Video Editorial">
                {item.editorial_synced_at ? when(item.editorial_synced_at) : "Belum pernah"}
              </Fact>
              <Fact label="Sinkronisasi Git Repository">
                {item.repository_synced_at ? when(item.repository_synced_at) : "Belum pernah"}
              </Fact>
              {repository && (
                <>
                  <Fact label="Repositori">{repository.url}</Fact>
                  <Fact label="Path">{repository.path}</Fact>
                  {repository.branch && <Fact label="Branch">{repository.branch}</Fact>}
                  {repository.commit && <Fact label="Commit">{repository.commit}</Fact>}
                </>
              )}
              {item.workflow_instance_id && <Fact label="ID job">{item.workflow_instance_id}</Fact>}
            </dl>
          </section>
        );
        const tautan = (
          <section className="panel" aria-labelledby="tautan-title">
            <h3 id="tautan-title">Tautan & artefak</h3>
            {jobs.size + artifacts.size === 0 && !video && !repositoryUrl ? (
              <p className="empty">Belum ada tautan. Tautan muncul setelah engine menerima paket atau repositori terdaftar.</p>
            ) : (
              <ul className="links">
                {[...jobs].map((id) => (
                  <li key={`job-${id}`}>
                    <a href={`#/jobs/${id}`}>Job produksi</a>
                  </li>
                ))}
                {[...artifacts].map((id) => (
                  <li key={`artifact-${id}`}>
                    <a href={`#/audit/artifact/${id}`}>Audit artefak</a> <span className="muted">{String(id).slice(0, 8)}</span>
                  </li>
                ))}
                {video && (
                  <li>
                    <a href={video} target="_blank" rel="noopener noreferrer">
                      Video terbit
                    </a>
                  </li>
                )}
                {repositoryUrl && (
                  <li>
                    <a href={repositoryUrl} target="_blank" rel="noopener noreferrer">
                      Repositori
                    </a>
                  </li>
                )}
              </ul>
            )}
          </section>
        );
        return (
          <>
            <nav className="crumbs" aria-label="Lokasi">
              <a href="#/inventaris">Inventaris</a>
              <span aria-hidden="true">/</span>
              <span aria-current="page">
                {item.package_id} / {item.package_revision}
              </span>
            </nav>
            <section className="panel item-head" aria-labelledby="item-title">
              <h2 id="item-title">
                {item.package_id} / {item.package_revision}
              </h2>
              <p className="muted">{item.title ?? "Belum ada judul"}</p>
              <dl className="strip">
                <Stat label="Posisi">
                  <PosisiBadge posisi={item.posisi} />
                </Stat>
                <Stat label="Status editorial">
                  <EditorialBadge status={item.editorial_status} short />
                </Stat>
                <Stat label="Status engine">
                  <EngineBadge engine={item.engine} short />
                </Stat>
                <Stat label="Sumber utama">
                  <SourceBadge source={item.first_seen_by} />
                </Stat>
                <Stat label="Terbit">{item.published_at ? when(item.published_at) : "Belum terbit"}</Stat>
                <Stat label="Diperbarui">{recent(item.updated_at)}</Stat>
                <Stat label="Tahap">{artifactLabel(item.artifact_type)}</Stat>
                <Stat label="Topic">
                  {item.topic_id ? (
                    <a href={`#/inventaris?topic_id=${encodeURIComponent(item.topic_id)}`}>{item.topic_id}</a>
                  ) : (
                    "-"
                  )}
                </Stat>
                <Stat label="ID paket">{item.package_id}</Stat>
                <Stat label="Revisi">{item.package_revision}</Stat>
              </dl>
            </section>
            {/* A Studio package carries its Video's ID as the package ID. */}
            <VideoNextStep
              videoId={item.package_id}
              fallback={{
                studio: false,
                editorialStatus: item.editorial_status,
                shadow: false,
                pendingGate: null,
                tasks: [],
                engine: item.engine,
              }}
            />
            <Tabs panels={{ riwayat, detail: detailTab, tautan }} />
          </>
        );
      }}
    </Loaded>
  );
}
