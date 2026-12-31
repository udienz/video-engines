/** Pages about the machinery behind a Video. The menu keeps them in one closed group. */
export const TECHNICAL: ReadonlySet<string> = new Set([
  "jobs", "inventaris", "graph", "workers", "artifacts", "audit",
]);

// Settings stays in the menu: it is where a hidden entry is brought back.
export const SECTIONS = [
  ["ringkasan", "Ringkasan", "home"],
  ["jobs", "Job", "layers"],
  ["studio", "Studio", "clapper"],
  ["kalender", "Kalender", "clock"],
  ["inventaris", "Inventaris", "inbox"],
  ["visual-assets", "Aset Visual", "frame"],
  ["graph", "Grafik Task", "graph"],
  ["workers", "Worker", "server"],
  ["artifacts", "Artifak", "folder"],
  ["qc", "QC & Persetujuan", "shield"],
  ["audit", "Log Audit", "list"],
  ["pengaturan", "Pengaturan", "gear"],
] as const;
