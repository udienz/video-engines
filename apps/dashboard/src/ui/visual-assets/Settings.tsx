import { Code, Failure, Panel } from "../parts";
import { when } from "../format";
import { gateText, type Status } from "./api";
import { Facts, VaBadge } from "./parts";
import type { Resource } from "../hooks";

const LIMIT_NOTES: Record<string, string> = {
  max_batch_items: "Jumlah item paling banyak dalam satu batch impor.",
  max_item_bytes: "Ukuran berkas terbesar yang diterima satu item.",
  max_texture_dimension: "Sisi terpanjang tekstur yang masih diterima.",
  preview_seconds: "Panjang cuplikan pratinjau yang dirender.",
  preview_fps: "Bingkai per detik cuplikan pratinjau.",
  preview_width: "Lebar cuplikan pratinjau dalam piksel.",
  preview_height: "Tinggi cuplikan pratinjau dalam piksel.",
  jobs_enabled: "Apakah koordinator job berjalan di proses API ini.",
  jobs_interval_seconds: "Jarak antar putaran koordinator.",
  job_max_attempts: "Percobaan paling banyak sebelum sebuah job dinyatakan gagal.",
  preview_concurrency: "Jumlah pratinjau yang boleh berjalan bersamaan (selalu 1 di lab).",
  resource_gate: "Mode gerbang resource: enforced membaca status host, permissive melewatinya.",
};

/** The numbers this deployment runs with, read from the API rather than written down here. */
export function Settings({ status }: { status: Resource<Status> }) {
  return (
    <div className="grid gap-3">
      <Panel
        icon="gear"
        title="Settings"
        note="Nilai di bawah datang dari konfigurasi deployment; halaman ini menampilkannya, tidak menebaknya."
      >
        {status.error && <Failure error={status.error} onRetry={status.reload} />}
        {!status.data && !status.error && (
          <p className="loading" role="status">
            Memuat batas…
          </p>
        )}
        {status.data && (
          <>
            <Facts
              rows={[
                ["Koordinator", status.data.enabled ? "aktif" : "nonaktif"],
                ["Gerbang resource", <VaBadge key="gate" label={gateText(status.data.gate)[0]} tone={gateText(status.data.gate)[1]} />],
                ["Jadwal terdaftar", String(status.data.schedules)],
              ]}
            />
            <h4>Batas</h4>
            <ul className="va-checks">
              {Object.entries(status.data.limits).map(([key, value]) => (
                <li key={key} className="warn">
                  <strong>
                    <Code>{key}</Code> = {String(value)}
                  </strong>
                  <br />
                  <span className="muted">{LIMIT_NOTES[key] ?? "Batas teknis dari konfigurasi API."}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </Panel>

      <Panel
        icon="server"
        title="Gerbang resource"
        note="Gerbang membaca status yang dipublikasikan host, lalu memori dan ruang disk yang tersisa."
      >
        {status.data ? (
          <Facts
            rows={[
              ["Status", status.data.gate.ok ? "boleh berjalan" : String(status.data.gate.code ?? "ditahan")],
              [
                "Detail",
                <Code key="detail">{JSON.stringify(status.data.gate.detail ?? {}, null, 1)}</Code>,
              ],
              [
                "Diperiksa",
                status.data.gate.checked_at ? when(String(status.data.gate.checked_at)) : "tidak dicatat",
              ],
            ]}
          />
        ) : (
          <p className="muted">Belum ada jawaban dari API.</p>
        )}
      </Panel>

      <Panel icon="list" title="Antrean saat ini" note="Angka ini ikut berubah saat koordinator bekerja.">
        {status.data ? (
          <Facts
            rows={[
              ["Menunggu", String(status.data.queue.waiting)],
              ["Berjalan", String(status.data.queue.running)],
              ["Gagal", String(status.data.queue.failed)],
              ["Total job", String(status.data.queue.jobs)],
              ["Item batch gagal", String(status.data.counts.batch_items_failed)],
            ]}
          />
        ) : (
          <p className="muted">Belum ada jawaban dari API.</p>
        )}
      </Panel>
    </div>
  );
}
