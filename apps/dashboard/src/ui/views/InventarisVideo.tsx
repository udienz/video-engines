import { useCallback, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { translate } from "../i18n";
import { Paged } from "../Paged";
import { PageNav } from "../PageNav";
import { Loaded } from "../parts";
import { EditorialBadge, EngineBadge, PosisiBadge } from "./Inventaris";
import { Entry } from "./InventarisItem";
import { VideoNextStep } from "./NextStep";
import { OtherPlatforms } from "./OtherPlatforms";
import { PublicationMetadata } from "./PublicationMetadata";

type Video = Schemas["VideoRow"];
type Event = Schemas["VideoTimelineEvent"];

const videoHref = (id: string) => `#/inventaris/video/${encodeURIComponent(id)}`;
const FORMATS = ["short", "long"] as const;
const FINALS = ["true", "false"] as const;
const pick = <T extends string>(allowed: readonly T[], value: string | null) =>
  allowed.find((candidate) => candidate === value) ?? "";

/** The two ways into the inventory: by package, or by Video. */
export function InventoryModes({ current }: { current: "paket" | "video" }) {
  return (
    <nav className="crumbs" aria-label={translate("Tampilan inventaris")}>
      <a href="#/inventaris" aria-current={current === "paket" ? "page" : undefined}>
        {translate("Per paket")}
      </a>
      <span aria-hidden="true">/</span>
      <a href="#/inventaris/video" aria-current={current === "video" ? "page" : undefined}>
        {translate("Per Video")}
      </a>
    </nav>
  );
}

const FinalBadge = ({ at }: { at: string | null }) =>
  at ? (
    <span className="badge good">{translate("Final")}</span>
  ) : (
    <span className="badge plain">{translate("Belum final")}</span>
  );

interface Episode {
  key: string;
  title: string;
  videos: Video[];
}
interface Series {
  key: string;
  title: string;
  episodes: Episode[];
}
interface Topic {
  key: string;
  title: string;
  series: Series[];
}

/** Topic, then Series, then Episode: the order the server already sorted the Videos in. */
function group(videos: Video[]): Topic[] {
  const topics: Topic[] = [];
  for (const v of videos) {
    const topicKey = v.topic_id ?? "";
    let topic = topics.find((t) => t.key === topicKey);
    if (!topic) {
      topic = {
        key: topicKey,
        title: v.topic_title ?? v.topic_id ?? translate("Tanpa Topic"),
        series: [],
      };
      topics.push(topic);
    }
    const seriesKey = v.series_id ?? "";
    let series = topic.series.find((s) => s.key === seriesKey);
    if (!series) {
      series = {
        key: seriesKey,
        title: v.series_title ?? v.series_id ?? translate("Tanpa Series"),
        episodes: [],
      };
      topic.series.push(series);
    }
    const episodeKey = v.family_id ?? v.video_id;
    let episode = series.episodes.find((e) => e.key === episodeKey);
    if (!episode) {
      const number =
        v.episode_number === null
          ? ""
          : translate("Episode {number}", { number: v.episode_number });
      const name = v.family_title ?? (v.family_id ? "" : translate("Video tanpa Family"));
      episode = { key: episodeKey, title: [number, name].filter(Boolean).join(": ") || episodeKey, videos: [] };
      series.episodes.push(episode);
    }
    episode.videos.push(v);
  }
  return topics;
}

function VideoEntry({ video: v }: { video: Video }) {
  return (
    <li>
      <a href={videoHref(v.video_id)} className="inline-flex min-h-11 min-w-0 items-center break-all">{v.video_id}</a>
      <span className="badge plain">
        {[v.lang, v.format, v.edition].filter(Boolean).join(" · ")}
      </span>
      <FinalBadge at={v.finalized_at} />
      {v.latest && <PosisiBadge posisi={v.latest.posisi} />}
      <small className="block">
        {translate("{title} · {count} paket", {
          title: v.title ?? translate("Belum ada judul"),
          count: v.package_count,
        })}
        {v.latest ? ` · ${recent(v.latest.updated_at)}` : ""}
      </small>
    </li>
  );
}

export function InventarisVideos() {
  const [query, setQuery] = useHashQuery();
  const view = useView("inventory_videos", { filters: ["lang", "format", "final"], pageSize: 100, sorts: ["video", "title", "updated", "packages"], extra: ["topic_id"] });
  const lang = view.filters.lang.slice(0, 20);
  const format = pick(FORMATS, view.filters.format);
  const final = pick(FINALS, view.filters.final);
  const { pageSize = 100, sort, order } = view;
  const topic = (query.get("topic_id") ?? "").slice(0, 200);
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const ids = [useId(), useId(), useId()];
  const load = useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/videos", {
            params: {
              query: {
                lang: lang || undefined,
                format: (format || undefined) as never,
                final: final ? final === "true" : undefined,
                topic_id: topic || undefined,
                page,
                page_size: pageSize,
                sort: sort as "video",
                order,
              },
            },
          }),
        ),
      [lang, format, final, topic, page, pageSize, sort, order],
  );
  const list = useResource(useWhenReady(view.ready, load));
  return (
    <div className="panel inventory">
      <InventoryModes current="video" />
      <div className="inventory-tools">
        <div className="filter">
          <label htmlFor={ids[0]}>{translate("Bahasa")}</label>
          <NativeSelect id={ids[0]} value={lang} onChange={(e) => view.setFilters({ lang: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            {["id", "en", "ar"].map((code) => (
              <option key={code} value={code}>
                {code}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1]}>{translate("Format")}</label>
          <NativeSelect id={ids[1]} value={format} onChange={(e) => view.setFilters({ format: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            <option value="short">{translate("Short")}</option>
            <option value="long">{translate("Long")}</option>
          </NativeSelect>
          <label htmlFor={ids[2]}>{translate("Final")}</label>
          <NativeSelect id={ids[2]} value={final} onChange={(e) => view.setFilters({ final: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            <option value="true">{translate("Final")}</option>
            <option value="false">{translate("Belum final")}</option>
          </NativeSelect>
        </div>
      </div>
      <ViewOptions
        view={view}
        sorts={[
          ["updated:desc", translate("Terakhir diperbarui")],
          ["updated:asc", translate("Paling lama diperbarui")],
          ["title:asc", translate("Judul A–Z")],
          ["title:desc", translate("Judul Z–A")],
          ["video:asc", translate("ID Video A–Z")],
          ["video:desc", translate("ID Video Z–A")],
          ["packages:desc", translate("Paket terbanyak")],
          ["packages:asc", translate("Paket tersedikit")],
        ]}
      />
      <Loaded resource={list} what={translate("Video")}>
        {(result) =>
          result.items.length === 0 && result.total > 0 ? (
            <>
              <p className="empty">{translate("Halaman ini kosong. Daftarnya lebih pendek dari itu.")}</p>
              <PageNav
                page={result.page}
                pages={Math.ceil(result.total / result.page_size)}
                onChange={(n) => setQuery({ page: String(n) })}
              />
            </>
          ) : result.items.length === 0 ? (
            <p className="empty">
              {lang || format || final || topic
                ? translate("Belum ada Video yang cocok dengan filter ini.")
                : translate("Belum ada Video.")}{" "}
              {translate(
                "Video muncul setelah engine menerima paket versi 2 atau Video Editorial mendaftarkan",
              )}{" "}
              <code>video_id</code>.
            </p>
          ) : (
            <>
              {/* A chosen order is one flat list; grouping would undo it. */}
              {sort && (
                <ul className="video-list">
                  {result.items.map((v) => (
                    <VideoEntry key={v.video_id} video={v} />
                  ))}
                </ul>
              )}
              {group(sort ? [] : result.items).map((t) => (
                <section key={t.key} className="video-group" aria-label={translate("Topic {name}", { name: t.title })}>
                  <h3>{t.title}</h3>
                  {t.series.map((s) => (
                    <div key={s.key}>
                      <h4>{s.title}</h4>
                      {s.episodes.map((e) => (
                        <div key={e.key} className="video-episode">
                          <h5>{e.title}</h5>
                          <ul className="video-list">
                            {e.videos.map((v) => (
                              <VideoEntry key={v.video_id} video={v} />
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  ))}
                </section>
              ))}
              <div className="pager-bar">
                <p>
                  {translate("Menampilkan {from}–{to} dari {total} Video", {
                    from: (result.page - 1) * result.page_size + 1,
                    to: (result.page - 1) * result.page_size + result.items.length,
                    total: result.total,
                  })}
                </p>
                <PageNav
                  page={result.page}
                  pages={Math.ceil(result.total / result.page_size)}
                  onChange={(n) => setQuery({ page: String(n) })}
                />
              </div>
            </>
          )
        }
      </Loaded>
    </div>
  );
}

const TABS = [
  ["revisi", "Revisi"],
  ["jobs", "Jobs"],
  ["qc", "QC"],
  ["approval", "Approval"],
  ["publikasi", "Publikasi"],
  ["linimasa", "Linimasa"],
] as const;
type TabKey = (typeof TABS)[number][0];

const KINDS: Record<Exclude<TabKey, "revisi" | "linimasa">, (kind: string) => boolean> = {
  jobs: (k) => k.startsWith("render.") || k.startsWith("workflow.") || k === "intake.accepted",
  qc: (k) => k.startsWith("qc."),
  approval: (k) => k.startsWith("approval."),
  publikasi: (k) => k.startsWith("publication."),
};

function Tabs({ panels }: { panels: Record<TabKey, ReactNode> }) {
  const [open, setOpen] = useState<TabKey>("revisi");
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
      <div role="tablist" aria-label={translate("Isi Video")}>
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

function Events({ events, empty }: { events: Event[]; empty: string }) {
  if (events.length === 0) return <p className="empty">{empty}</p>;
  return (
    <ul className="timeline">
      {events.map((event) => (
        <li key={event.id}>
          <small className="muted">
            {event.package_id} / {event.package_revision}
          </small>
          <ol className="timeline">
            <Entry event={event} />
          </ol>
        </li>
      ))}
    </ul>
  );
}

export function InventarisVideo({ videoId }: { videoId: string }) {
  const detail = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/videos/{video_id}", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  return (
    <Loaded resource={detail} what={translate("Video")}>
      {({ video, revisions, timeline }) => {
        const only = (tab: keyof typeof KINDS) => timeline.filter((e) => KINDS[tab](e.kind));
        const revisi =
          revisions.length === 0 ? (
            <p className="empty">{translate("Belum ada artefak untuk Video ini.")}</p>
          ) : (
            <Paged items={revisions}>
              {(shown) => (
                <div className="scroll" role="region" aria-label={translate("Revisi")} tabIndex={0}>
                  <table className="w-full text-sm">
                    <caption className="visually-hidden">{translate("Revisi Video")}</caption>
                    <thead>
                      <tr>
                        <th scope="col">{translate("Revisi Video")}</th>
                        <th scope="col">{translate("Paket")}</th>
                        <th scope="col">{translate("Status editorial")}</th>
                        <th scope="col">{translate("Status engine")}</th>
                        <th scope="col">{translate("Input render")}</th>
                        <th scope="col">{translate("Diperbarui")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map(({ video_revision, item, render_fingerprint, same_render_input_as }) => (
                        <tr key={`${item.package_id}/${item.package_revision}`}>
                          <td>{video_revision ?? "-"}</td>
                          <td>
                            <a
                              href={`#/inventaris/${encodeURIComponent(item.package_id)}/${encodeURIComponent(item.package_revision)}`}
                            >
                              {item.package_id} / {item.package_revision}
                            </a>
                          </td>
                          <td>
                            <EditorialBadge status={item.editorial_status} short />
                          </td>
                          <td>
                            <EngineBadge engine={item.engine} short />
                          </td>
                          <td>
                            {render_fingerprint ? (
                              <>
                                <code title={render_fingerprint}>{render_fingerprint.slice(0, 8)}</code>
                                {same_render_input_as && (
                                  <small className="block">
                                    {translate("sama dengan r{revision}", { revision: same_render_input_as })}
                                  </small>
                                )}
                              </>
                            ) : (
                              <span className="muted">{translate("Belum tercatat")}</span>
                            )}
                          </td>
                          <td>{recent(item.updated_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Paged>
          );
        return (
          <>
            <nav className="crumbs" aria-label={translate("Lokasi")}>
              <a href="#/inventaris/video">{translate("Per Video")}</a>
              <span aria-hidden="true">/</span>
              <span aria-current="page">{video.video_id}</span>
            </nav>
            <section className="panel item-head" aria-labelledby="video-title">
              <h2 id="video-title">{video.video_id}</h2>
              <p className="muted">{video.title ?? translate("Belum ada judul")}</p>
              <dl className="strip">
                <div>
                  <dt>{translate("Topic")}</dt>
                  <dd>
                    {video.topic_id ? (
                      <a href={`#/inventaris/video?topic_id=${encodeURIComponent(video.topic_id)}`}>
                        {video.topic_title ?? video.topic_id}
                      </a>
                    ) : (
                      "-"
                    )}
                  </dd>
                </div>
                <div>
                  <dt>{translate("Series")}</dt>
                  <dd>{video.series_title ?? video.series_id ?? "-"}</dd>
                </div>
                <div>
                  <dt>{translate("Episode")}</dt>
                  <dd>{video.episode_number ?? "-"}</dd>
                </div>
                <div>
                  <dt>{translate("Bahasa")}</dt>
                  <dd>{video.language ?? video.lang ?? "-"}</dd>
                </div>
                <div>
                  <dt>{translate("Format")}</dt>
                  <dd>
                    {video.format ?? "-"} · {video.edition ?? "-"}
                  </dd>
                </div>
                <div>
                  <dt>{translate("Final")}</dt>
                  <dd>{video.finalized_at ? when(video.finalized_at) : translate("Belum final")}</dd>
                </div>
              </dl>
            </section>
            <VideoNextStep
              videoId={video.video_id}
              fallback={{
                studio: false,
                editorialStatus: video.latest?.editorial_status ?? null,
                shadow: false,
                pendingGate: null,
                tasks: [],
                engine: video.latest?.engine ?? null,
              }}
            />
            <Tabs
              panels={{
                revisi,
                jobs: <Events events={only("jobs")} empty={translate("Belum ada job untuk Video ini.")} />,
                qc: <Events events={only("qc")} empty={translate("Belum ada hasil QC.")} />,
                approval: (
                  <Events
                    events={only("approval")}
                    empty={translate("Belum ada keputusan approval.")}
                  />
                ),
                publikasi: (
                  <>
                    <Events events={only("publikasi")} empty={translate("Belum ada publikasi.")} />
                    {video.final_publication_id && (
                      <>
                        <PublicationMetadata publicationId={video.final_publication_id} />
                        <OtherPlatforms videoId={video.video_id} />
                      </>
                    )}
                  </>
                ),
                linimasa: <Events events={timeline} empty={translate("Belum ada peristiwa.")} />,
              }}
            />
          </>
        );
      }}
    </Loaded>
  );
}
