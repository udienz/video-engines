/** Words for Studio's own states. Editorial statuses reuse `editorialLabel` from labels.ts. */

export const MODES: Record<string, [string, string]> = {
  automatic: [
    "Otomatis",
    "Naskah dan paket disetujui otomatis. Setelah lolos QC, video diunggah sebagai privat jika unggah otomatis aktif untuk tujuan ini. Jika tidak, Anda menyetujui unggahan di tab Terbit.",
  ],
  assisted: ["Dibantu", "Anda menyetujui naskah; pengiriman berjalan sendiri bila lolos gerbang."],
  manual: ["Manual", "Anda menyetujui naskah dan pengiriman."],
};
export const MODE_KEYS = Object.keys(MODES);
export const modeLabel = (mode: string) => MODES[mode]?.[0] ?? mode;

const KINDS: Record<string, string> = {
  discover: "Riset topik",
  develop: "Menulis naskah",
  revise: "Merevisi naskah",
  translate: "Menerjemahkan",
  package: "Menyusun paket",
  scene_visual: "Visual scene",
};
export const kindLabel = (kind: string) => KINDS[kind] ?? kind;

const GATES: Record<string, string> = {
  script_review: "Persetujuan naskah",
  pre_handoff: "Persetujuan pengiriman",
};
export const gateLabel = (gate: string) => GATES[gate] ?? gate;

const GATE_STATUS: Record<string, [string, "good" | "warn" | "bad" | "plain"]> = {
  pending: ["Menunggu Anda", "warn"],
  approved: ["Disetujui", "good"],
  auto: ["Lolos otomatis", "good"],
  rejected: ["Ditolak", "bad"],
};
export const gateStatusLabel = (status: string) => GATE_STATUS[status]?.[0] ?? status;
export const gateStatusTone = (status: string) => GATE_STATUS[status]?.[1] ?? "plain";

const TASK_STATUS: Record<string, [string, "good" | "busy" | "warn" | "bad" | "plain"]> = {
  queued: ["Antre", "plain"],
  claimed: ["Dikerjakan", "busy"],
  succeeded: ["Selesai", "good"],
  failed: ["Gagal", "bad"],
  hold: ["Ditahan", "warn"],
  cancelled: ["Dibatalkan", "plain"],
};
export const taskStatusLabel = (status: string) => TASK_STATUS[status]?.[0] ?? status;
export const taskStatusTone = (status: string) => TASK_STATUS[status]?.[1] ?? "plain";

export const INPUT_TYPES: Record<string, [string, string, string]> = {
  brief: [
    "Brief video",
    "Tulis ide atau pertanyaan yang ingin dijawab video.",
    "Mis. Kenapa api lilin berbentuk tetesan air mata?",
  ],
  raw_script: [
    "Naskah mentah",
    "Tempel naskah yang sudah ada; Studio merapikan dan menyusun scene.",
    "Tempel naskah narasi di sini.",
  ],
};
