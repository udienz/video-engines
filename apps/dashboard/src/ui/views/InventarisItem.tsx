import { useCallback, useId, useRef, useState, type KeyboardEvent } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent, when } from "../format";
import { Icon } from "../icons";
import { useResource } from "../hooks";
import { translate } from "../i18n";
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
      return to
        ? translate("{from} → {to}", {
            from: from ? editorialLabel(from) : translate("Belum ada status"),
            to: editorialLabel(to),
          })
        : null;
    }
    case "render.attempt_started":
      return translate("Percobaan ke-{number}", { number: String(d.attempt_number ?? "?") });
    case "render.attempt_finished": {
      const code = text(d.failure_reason_code);
      return (
        translate("Percobaan ke-{number}, {state}", {
          number: String(d.attempt_number ?? "?"),
          state: text(d.state) ?? "?",
        }) + (code ? `, ${reasonLabel(code)}` : "")
      );
    }
    case "qc.completed":
      return translate("Hasil {verdict}, pemeriksa {checker}", {
        verdict: text(d.verdict) ?? "?",
        checker: text(d.checker) ?? "?",
      });
    case "approval.decided":
      return translate("{decision} untuk {destination}", {
        decision: text(d.decision) ?? "?",
        destination: text(d.destination) ?? "?",
      });
    case "publication.handoff":
      return text(d.destination)
        ? translate("Tujuan {destination}", { destination: text(d.destination) ?? "?" })
        : null;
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
          {isLate(event) && <span className="badge warn">{translate("dicatat susulan")}</span>}
          {event.approximate && <span className="badge plain">{translate("perkiraan")}</span>}
        </p>
        {note && <p>{note}</p>}
        <p className="timeline-times">
          <span>{translate("Terjadi {time}", { time: when(event.occurred_at) })}</span>
          <span>{translate("Dicatat {time}", { time: when(event.recorded_at) })}</span>
        </p>
        {(event.job_id || event.artifact_id || url) && (
          <p className="timeline-links">
            {event.job_id && <a href={`#/jobs/${event.job_id}`}>{translate("Lihat job")}</a>}
            {event.artifact_id && (
              <a href={`#/audit/artifact/${event.artifact_id}`}>{translate("Audit artefak")}</a>
            )}
            {url && (
              <a href={url} target="_blank" rel="noopener noreferrer">
                {translate("Buka video terbit")}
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
      <div role="tablist" aria-label={translate("Isi paket")}>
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
            {translate(label)}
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
    <Loaded resource={detail} what={translate("paket")}>
      {({ item, timeline }) => {
        const repository = item.repository as Record<string, string | null> | null;
        const video = safeUrl(item.published_url);
        const repositoryUrl = safeUrl(repository?.url ?? null);
        const jobs = new Set([item.workflow_instance_id, ...timeline.map((e) => e.job_id)].filter(Boolean));
        const artifacts = new Set(timeline.map((e) => e.artifact_id).filter(Boolean));
        const riwayat = (
          <div className="split">
            <section className="panel" aria-labelledby="riwayat-title">
              <h3 id="riwayat-title">{translate("Riwayat pekerjaan")}</h3>
              <p className="muted">
                {translate("Kejadian dari producer dan dari catatan engine, urut menurut waktu terjadi.")}
              </p>
              {timeline.length === 0 ? (
                <p className="empty">
                  {translate(
                    "Belum ada kejadian. Riwayat terisi setelah producer melaporkan event atau engine menerima paket ini.",
                  )}
                </p>
              ) : (
                <ol className="timeline" aria-label={translate("Riwayat")}>
                  {timeline.map((event) => (
                    <Entry key={event.id} event={event} />
                  ))}
                </ol>
              )}
            </section>
            <div className="side">
              <section className="panel" aria-labelledby="ringkasan-title">
                <h3 id="ringkasan-title">{translate("Ringkasan")}</h3>
                <dl className="facts">
                  <Fact label={translate("Sumber registrasi")}>{sourceLabel(item.first_seen_by)}</Fact>
                  <Fact label={translate("Pertama terdaftar")}>{when(item.created_at)}</Fact>
                  <Fact label={translate("Status editorial saat ini")}>
                    <EditorialBadge status={item.editorial_status} />
                  </Fact>
                  <Fact label={translate("Status engine saat ini")}>
                    <EngineBadge engine={item.engine} />
                    {item.engine?.stage && (
                      <small className="block">
                        {translate("Tahap: {stage}", { stage: item.engine.stage })}
                      </small>
                    )}
                  </Fact>
                  <Fact label={translate("Waktu terbit")}>
                    {item.published_at ? when(item.published_at) : translate("Belum terbit")}
                  </Fact>
                  {video && (
                    <Fact label={translate("Tautan video")}>
                      <a href={video} target="_blank" rel="noopener noreferrer">
                        {translate("Buka video terbit")}
                      </a>
                    </Fact>
                  )}
                </dl>
              </section>
              <section className="panel note" aria-labelledby="catatan-title">
                <h3 id="catatan-title">{translate("Catatan")}</h3>
                <p>{translate("Otoritas status editorial: Video Editorial")}</p>
                <p className="muted">
                  {translate(
                    "Riwayat ini gabungan dari peristiwa eksternal (inventaris) dan catatan operasional Video Engines.",
                  )}
                </p>
              </section>
            </div>
          </div>
        );
        const detailTab = (
          <section className="panel" aria-labelledby="detail-title">
            <h3 id="detail-title">{translate("Detail & metadata")}</h3>
            <dl className="facts">
              <Fact label={translate("Judul")}>
                {item.title ?? translate("Belum ada judul")}
              </Fact>
              <Fact label={translate("Sinkronisasi Video Editorial")}>
                {item.editorial_synced_at ? when(item.editorial_synced_at) : translate("Belum pernah")}
              </Fact>
              <Fact label={translate("Sinkronisasi Git Repository")}>
                {item.repository_synced_at ? when(item.repository_synced_at) : translate("Belum pernah")}
              </Fact>
              {repository && (
                <>
                  <Fact label={translate("Repositori")}>{repository.url}</Fact>
                  <Fact label={translate("Path")}>{repository.path}</Fact>
                  {repository.branch && (
                    <Fact label={translate("Branch")}>{repository.branch}</Fact>
                  )}
                  {repository.commit && (
                    <Fact label={translate("Commit")}>{repository.commit}</Fact>
                  )}
                </>
              )}
              {item.workflow_instance_id && (
                <Fact label={translate("ID job")}>{item.workflow_instance_id}</Fact>
              )}
            </dl>
          </section>
        );
        const tautan = (
          <section className="panel" aria-labelledby="tautan-title">
            <h3 id="tautan-title">{translate("Tautan & artefak")}</h3>
            {jobs.size + artifacts.size === 0 && !video && !repositoryUrl ? (
              <p className="empty">
                {translate(
                  "Belum ada tautan. Tautan muncul setelah engine menerima paket atau repositori terdaftar.",
                )}
              </p>
            ) : (
              <ul className="links">
                {[...jobs].map((id) => (
                  <li key={`job-${id}`}>
                    <a href={`#/jobs/${id}`}>{translate("Job produksi")}</a>
                  </li>
                ))}
                {[...artifacts].map((id) => (
                  <li key={`artifact-${id}`}>
                    <a href={`#/audit/artifact/${id}`}>{translate("Audit artefak")}</a>{" "}
                    <span className="muted">{String(id).slice(0, 8)}</span>
                  </li>
                ))}
                {video && (
                  <li>
                    <a href={video} target="_blank" rel="noopener noreferrer">
                      {translate("Video terbit")}
                    </a>
                  </li>
                )}
                {repositoryUrl && (
                  <li>
                    <a href={repositoryUrl} target="_blank" rel="noopener noreferrer">
                      {translate("Repositori")}
                    </a>
                  </li>
                )}
              </ul>
            )}
          </section>
        );
        return (
          <>
            <nav className="crumbs" aria-label={translate("Lokasi")}>
              <a href="#/inventaris">{translate("Inventaris")}</a>
              <span aria-hidden="true">/</span>
              <span aria-current="page">
                {item.package_id} / {item.package_revision}
              </span>
            </nav>
            <section className="panel item-head" aria-labelledby="item-title">
              <h2 id="item-title">
                {item.package_id} / {item.package_revision}
              </h2>
              <p className="muted">{item.title ?? translate("Belum ada judul")}</p>
              <dl className="strip">
                <Stat label={translate("Posisi")}>
                  <PosisiBadge posisi={item.posisi} />
                </Stat>
                <Stat label={translate("Status editorial")}>
                  <EditorialBadge status={item.editorial_status} short />
                </Stat>
                <Stat label={translate("Status engine")}>
                  <EngineBadge engine={item.engine} short />
                </Stat>
                <Stat label={translate("Sumber utama")}>
                  <SourceBadge source={item.first_seen_by} />
                </Stat>
                <Stat label={translate("Terbit")}>
                  {item.published_at ? when(item.published_at) : translate("Belum terbit")}
                </Stat>
                <Stat label={translate("Diperbarui")}>{recent(item.updated_at)}</Stat>
                <Stat label={translate("Tahap")}>{artifactLabel(item.artifact_type)}</Stat>
                <Stat label={translate("Topic")}>
                  {item.topic_id ? (
                    <a href={`#/inventaris?topic_id=${encodeURIComponent(item.topic_id)}`}>{item.topic_id}</a>
                  ) : (
                    "-"
                  )}
                </Stat>
                <Stat label={translate("ID paket")}>{item.package_id}</Stat>
                <Stat label={translate("Revisi")}>{item.package_revision}</Stat>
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
