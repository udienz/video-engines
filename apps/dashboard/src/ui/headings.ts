export const HEADINGS: Record<string, [string, string]> = {
  ringkasan: [
    "Ringkasan Operasional",
    "Status produksi, workers, QC, dan approval dalam satu tampilan.",
  ],
  jobs: ["Jobs", "Semua job produksi dan fasenya."],
  inventaris: ["Inventaris Video", "Daftar semua paket video yang pernah melalui Video Engines."],
  "sumber-git": ["Sumber Git", "Repositori yang dipindai untuk mengisi inventaris, dengan kredensial per sumber."],
  tasks: ["Task", "Percobaan, input, output, dan tindakan satu task."],
  graph: ["Task Graph", "Urutan dan ketergantungan task per job."],
  workers: ["Workers", "Status worker, heartbeat, dan kapabilitas."],
  artifacts: ["Artifacts", "Aset unggahan dan hasil task."],
  qc: ["QC & Approval", "Tinjau hasil, putuskan, lalu serahkan ke publikasi."],
  audit: ["Audit Log", "Siapa mengubah apa, kapan, dan mengapa."],
  pengaturan: ["Pengaturan", "Kelola konfigurasi intake, notifikasi, publikasi, dan cadangan."],
};

const NAME = "Video Engines";

/** The text of the browser tab: the page, then the product. Unknown pages have only the product. */
export function pageTitle(section: string): string {
  const title = HEADINGS[section]?.[0];
  return title ? `${title} · ${NAME}` : NAME;
}
