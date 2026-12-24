import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { type Resource } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Panel } from "../parts";
import { when } from "../format";
import {
  batchStateLabel,
  gateText,
  jobStatusLabel,
  jobTone,
  kindLabel,
  useOnce,
  type AssetPage,
  type Batch,
  type Job,
  type Status,
} from "./api";
import { Facts, Refresh, VaBadge } from "./parts";

const PAGES = [
  ["#/visual-assets/library", "Pustaka Aset", "Semua aset terdaftar beserta status versi terbarunya."],
  ["#/visual-assets/import", "Impor Aset", "Unggah berkas, tarik dari URL, atau jalankan manifest batch."],
  ["#/visual-assets/playground", "Playground", "Render pratinjau satu versi lewat worker produksi."],
  ["#/visual-assets/demands", "Permintaan Aset", "Kebutuhan visual dari Video yang belum punya aset."],
  ["#/visual-assets/queue", "Antrean Render", "Antrean job: jeda, lanjut, ulangi, batalkan, dan log."],
  ["#/visual-assets/review", "Tinjauan Mutu", "Putuskan draf dan versi karantina dengan alasan."],
  ["#/visual-assets/schedules", "Jadwal", "Pekerjaan berkala dengan cron Asia/Jakarta."],
  ["#/visual-assets/settings", "Pengaturan", "Batas teknis, gerbang resource, dan keadaan koordinator."],
];

function Count({ label, value, tone, href }: { label: string; value: number; tone: string; href: string }) {
  return (
    <li>
      <a className={`kpi va-count ${tone}`} href={href}>
        <span className="kpi-label">{label}</span>
        <strong>{value}</strong>
      </a>
    </li>
  );
}

/** The assets that wait for the owner, by name; nothing when none does. */
function Waiting({ drafts }: { drafts: Resource<AssetPage> }) {
  if (drafts.error) return <Failure error={drafts.error} onRetry={drafts.reload} />;
  if (!drafts.data?.items.length) return null;
  return (
    <Panel
      icon="shield"
      title={translate("Menunggu tinjauan")}
      note={translate("Aset ini baru bisa dipakai setelah versinya Anda setujui.")}
      link={{ href: "#/visual-assets/review", label: translate("Tinjauan Mutu") }}
    >
      <ul className="va-list">
        {drafts.data.items.map((asset) => (
          <li key={asset.id} className="va-row">
            <strong>
              <a href={`#/visual-assets/assets/${asset.id}`}>{asset.name}</a>
            </strong>
            <span className="muted">
              {asset.category} · {when(asset.updated_at)}
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export function Overview({ status }: { status: Resource<Status> }) {
  const jobs = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/work/jobs", { params: { query: { limit: 5 } } })), []),
  );
  const batches = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/work/imports")), []),
  );
  const drafts = useOnce(
    useCallback(
      () => unwrap(api.GET("/v1/owner/visual-assets", { params: { query: { status: "draft", limit: 5 } } })),
      [],
    ),
  );
  const data = status.data;
  const [gateMessage, gateTone] = data
    ? gateText(data.gate)
    : [translate("Memeriksa gerbang resource…"), "plain"];

  return (
    <div className="grid gap-3">
      <Panel
        icon="publish"
        title="Visual Asset Studio"
        note={translate("Impor, periksa, render, dan setujui aset visual tanpa meninggalkan dashboard.")}
        link={{ href: "#/visual-assets/library", label: translate("Pustaka Aset") }}
      >
        {status.error && <Failure error={status.error} onRetry={status.reload} />}
        {!data && !status.error && (
          <p className="loading" role="status">
            {translate("Memuat status…")}
          </p>
        )}
        {data && (
          <>
            <ul className="kpis">
              <Count label={translate("Aset")} value={data.counts.assets} tone="blue" href="#/visual-assets/library" />
              <Count label={translate("Menunggu tinjauan")} value={data.counts.draft} tone="amber" href="#/visual-assets/review" />
              <Count label={translate("Disetujui")} value={data.counts.approved} tone="green" href="#/visual-assets/library?status=approved" />
              <Count label={translate("Karantina")} value={data.counts.quarantined} tone="teal" href="#/visual-assets/review?state=quarantined" />
            </ul>
            <div className="va-row">
              <VaBadge label={gateMessage} tone={gateTone} />
              <span className="muted">
                {translate("Koordinator {state} · {waiting} menunggu · {running} berjalan · {failed} gagal · {previews} pratinjau selesai · {schedules} jadwal", {
                  state: data.enabled ? translate("aktif") : translate("nonaktif"),
                  waiting: data.queue.waiting,
                  running: data.queue.running,
                  failed: data.queue.failed,
                  previews: data.counts.previews,
                  schedules: data.schedules,
                })}
              </span>
            </div>
            <Facts
              rows={[
                [translate("Detik pratinjau"), <Code key="s">{String(data.limits.preview_seconds)}</Code>],
                [translate("Pratinjau bersamaan"), <Code key="c">{String(data.limits.preview_concurrency)}</Code>],
                [translate("Batas item batch"), <Code key="b">{String(data.limits.max_batch_items)}</Code>],
              ]}
            />
            <div className="actions">
              <Refresh
                onRefresh={() => {
                  status.reload();
                  jobs.reload();
                  batches.reload();
                  drafts.reload();
                }}
              />
            </div>
          </>
        )}
      </Panel>

      <Waiting drafts={drafts} />

      <Panel
        icon="list"
        title={translate("Halaman")}
        note={translate("Setiap halaman bekerja langsung ke API; tidak ada data contoh.")}
      >
        <ul className="va-list">
          {PAGES.map(([href, title, note]) => (
            <li key={href} className="va-row">
              <strong>
                <a href={href}>{translate(title)}</a>
              </strong>
              <span className="muted">{translate(note)}</span>
            </li>
          ))}
        </ul>
      </Panel>

      <div className="overview">
        <Panel
          icon="layers"
          title={translate("Job terakhir")}
          link={{ href: "#/visual-assets/queue", label: translate("Render Queue") }}
        >
          {jobs.error && <Failure error={jobs.error} onRetry={jobs.reload} />}
          {jobs.data && jobs.data.items.length === 0 && (
            <p className="empty">{translate("Belum ada job. Render satu pratinjau dari Playground.")}</p>
          )}
          {jobs.data && jobs.data.items.length > 0 && (
            <ul className="va-list">
              {jobs.data.items.map((job: Job) => (
                <li key={job.id} className="va-row">
                  <strong>{kindLabel(job.kind)}</strong>
                  <VaBadge label={jobStatusLabel(job.status)} tone={jobTone(job.status)} />
                  <span className="muted">{when(job.created_at)}</span>
                  {job.reason && <span className="muted">· {job.reason}</span>}
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel
          icon="plus"
          title={translate("Batch terakhir")}
          link={{ href: "#/visual-assets/import", label: translate("Impor Aset") }}
        >
          {batches.error && <Failure error={batches.error} onRetry={batches.reload} />}
          {batches.data && batches.data.items.length === 0 && (
            <p className="empty">{translate("Belum ada batch impor.")}</p>
          )}
          {batches.data && batches.data.items.length > 0 && (
            <ul className="va-list">
              {batches.data.items.slice(0, 4).map((batch: Batch) => (
                <li key={batch.id} className="va-row">
                  <strong>{batchStateLabel(batch.status)}</strong>
                  <span className="muted">
                    {translate("{succeeded}/{total} berhasil · {failed} gagal", {
                      succeeded: batch.succeeded,
                      total: batch.total,
                      failed: batch.failed,
                    })}
                  </span>
                  <span className="muted">{when(batch.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

    </div>
  );
}
