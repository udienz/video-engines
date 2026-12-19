import { translate } from "../i18n";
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
        note={translate(
          "Nilai di bawah datang dari konfigurasi deployment; halaman ini menampilkannya, tidak menebaknya.",
        )}
      >
        {status.error && <Failure error={status.error} onRetry={status.reload} />}
        {!status.data && !status.error && (
          <p className="loading" role="status">
            {translate("Memuat batas…")}
          </p>
        )}
        {status.data && (
          <>
            <Facts
              rows={[
                [translate("Koordinator"), status.data.enabled ? translate("aktif") : translate("nonaktif")],
                [
                  translate("Gerbang resource"),
                  <VaBadge
                    key="gate"
                    label={gateText(status.data.gate)[0]}
                    tone={gateText(status.data.gate)[1]}
                  />,
                ],
                [translate("Jadwal terdaftar"), String(status.data.schedules)],
              ]}
            />
            <h4>{translate("Batas")}</h4>
            <ul className="va-checks">
              {Object.entries(status.data.limits).map(([key, value]) => (
                <li key={key} className="warn">
                  <strong>
                    <Code>{key}</Code> = {String(value)}
                  </strong>
                  <br />
                  <span className="muted">
                    {translate(LIMIT_NOTES[key] ?? "Batas teknis dari konfigurasi API.")}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </Panel>

      <Panel
        icon="server"
        title={translate("Gerbang resource")}
        note={translate(
          "Gerbang membaca status yang dipublikasikan host, lalu memori dan ruang disk yang tersisa.",
        )}
      >
        {status.data ? (
          <Facts
            rows={[
              [
                translate("Status"),
                status.data.gate.ok
                  ? translate("boleh berjalan")
                  : String(status.data.gate.code ?? translate("ditahan")),
              ],
              [
                translate("Detail"),
                <Code key="detail">{JSON.stringify(status.data.gate.detail ?? {}, null, 1)}</Code>,
              ],
              [
                translate("Diperiksa"),
                status.data.gate.checked_at
                  ? when(String(status.data.gate.checked_at))
                  : translate("tidak dicatat"),
              ],
            ]}
          />
        ) : (
          <p className="muted">{translate("Belum ada jawaban dari API.")}</p>
        )}
      </Panel>

      <Panel
        icon="list"
        title={translate("Antrean saat ini")}
        note={translate("Angka ini ikut berubah saat koordinator bekerja.")}
      >
        {status.data ? (
          <Facts
            rows={[
              [translate("Menunggu"), String(status.data.queue.waiting)],
              [translate("Berjalan"), String(status.data.queue.running)],
              [translate("Gagal"), String(status.data.queue.failed)],
              [translate("Total job"), String(status.data.queue.jobs)],
              [translate("Item batch gagal"), String(status.data.counts.batch_items_failed)],
            ]}
          />
        ) : (
          <p className="muted">{translate("Belum ada jawaban dari API.")}</p>
        )}
      </Panel>
    </div>
  );
}
