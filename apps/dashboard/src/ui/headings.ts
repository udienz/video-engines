import { translate } from "./i18n";

export const HEADINGS: Record<string, [string, string]> = {
  ringkasan: [
    "Ringkasan Operasional",
    "Status produksi, workers, QC, dan approval dalam satu tampilan.",
  ],
  jobs: ["Job", "Semua job produksi dan fasenya."],
  studio: ["Studio Video", "Buat Video, tinjau naskah, dan pantau tugasnya sampai terkirim."],
  kalender: ["Kalender konten", "Jadwal yang akan datang dan produksi yang sudah berjalan."],
  inventaris: ["Inventaris Video", "Daftar semua paket video yang pernah melalui Video Engines."],
  tasks: ["Task", "Percobaan, input, output, dan tindakan satu task."],
  graph: ["Grafik Task", "Urutan dan ketergantungan task per job."],
  workers: ["Worker", "Status worker, heartbeat, dan kapabilitas."],
  artifacts: ["Artifak", "Aset unggahan dan hasil task."],
  qc: ["QC & Persetujuan", "Tinjau hasil, putuskan, lalu serahkan ke publikasi."],
  audit: ["Log Audit", "Siapa mengubah apa, kapan, dan mengapa."],
  "visual-assets": [
    "Visual Asset Studio",
    "Impor, periksa, render, dan setujui aset visual di satu tempat.",
  ],
  pengaturan: ["Pengaturan", "Pilihan yang sering dipakai tampil lebih dulu. Sisanya ada di Lanjutan."],
};

const NAME = "Video Engines";

/**
 * The text of the browser tab: the page, then the product. A non-production host keeps its name in
 * front of everything, because a rehearsal must never be mistaken for production.
 */
export function pageTitle(section: string, environment?: { environment: string; production: boolean }): string {
  const title = HEADINGS[section]?.[0];
  const page = title ? `${translate(title)} · ${NAME}` : NAME;
  return environment && !environment.production ? `[${environment.environment.toUpperCase()}] ${page}` : page;
}
