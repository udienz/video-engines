/** Words for Studio's own states. Editorial statuses reuse `editorialLabel` from labels.ts. */

import type { Schemas } from "../api/client";
import { translate } from "./i18n";
import { readLocale } from "./preferences";

type ProductionSkill = Schemas["ProductionSkillView"];

/** The preset a new form opens on: the server's pick, not the first by name. */
export const startingPreset = (presets: Schemas["PresetView"][]): string =>
  (presets.find((item) => item.preselected) ?? presets[0])?.preset_key ?? "";

/** The destinations a brand's videos may go to: its own, else the one for every brand. */
export const destinationsOf = (
  all: Schemas["DestinationOut"][],
  brand: string | null | undefined,
): Schemas["DestinationOut"][] =>
  all.filter(
    (item) =>
      item.brand_id === brand ||
      (item.serves_every_brand &&
        !all.some((own) => own.platform === item.platform && own.brand_id === brand)),
  );

/** The server's compatibility contract decides an explicit skill/style pair, never the label. */
export const styleAllowedFor = (skill: ProductionSkill | undefined, style: string): boolean =>
  !skill || style === "" || style === "auto" || skill.compatible_styles.includes(style);

export const MODES: Record<string, [string, string]> = {
  automatic: [
    "Otomatis",
    "Dikerjakan sampai selesai tanpa menunggu Anda. Penerbitan tetap menunggu keputusan Anda.",
  ],
  assisted: [
    "Dibantu",
    "Anda menyetujui naskah dulu, sisanya berjalan sendiri. Penerbitan tetap menunggu keputusan Anda.",
  ],
  manual: [
    "Manual",
    "Anda menyetujui naskah dan pengiriman. Penerbitan tetap menunggu keputusan Anda.",
  ],
};
export const MODE_KEYS = Object.keys(MODES);
export const modeLabel = (mode: string) => translate(MODES[mode]?.[0] ?? mode);

/** The server sends a style as its name with an availability suffix; both parts are translated. */
export function styleLabel(label: string): string {
  const match = /^(.*?)\s*\(((?:belum )?tersedia)\)$/.exec(label);
  return match ? `${translate(match[1])} (${translate(match[2])})` : translate(label);
}

/** What the bundled production skills are called for a person; any other skill keeps its name. */
const SKILLS: Record<string, string> = {
  "ve-explainer": "Penjelasan sains",
  "video-write": "Cerita dan naskah jadi",
};
export const skillLabel = (name: string) => (SKILLS[name] ? translate(SKILLS[name]) : name);

/** The name of an ISO language code in the dashboard's language, falling back to the code. */
export function languageLabel(code: string): string {
  try {
    return new Intl.DisplayNames([readLocale()], { type: "language" }).of(code) ?? code;
  } catch {
    return code;
  }
}

const KINDS: Record<string, string> = {
  discover: "Riset topik",
  develop: "Menulis naskah",
  revise: "Merevisi naskah",
  translate: "Menerjemahkan",
  package: "Menyusun paket",
  scene_visual: "Visual scene",
};
export const kindLabel = (kind: string) => translate(KINDS[kind] ?? kind);

const GATES: Record<string, string> = {
  script_review: "Persetujuan naskah",
  pre_handoff: "Persetujuan pengiriman",
};
export const gateLabel = (gate: string) => translate(GATES[gate] ?? gate);

const GATE_STATUS: Record<string, [string, "good" | "warn" | "bad" | "plain"]> = {
  pending: ["Menunggu Anda", "warn"],
  approved: ["Disetujui", "good"],
  auto: ["Lolos otomatis", "good"],
  rejected: ["Ditolak", "bad"],
};
export const gateStatusLabel = (status: string) => translate(GATE_STATUS[status]?.[0] ?? status);
export const gateStatusTone = (status: string) => GATE_STATUS[status]?.[1] ?? "plain";

const TASK_STATUS: Record<string, [string, "good" | "busy" | "warn" | "bad" | "plain"]> = {
  queued: ["Antre", "plain"],
  claimed: ["Dikerjakan", "busy"],
  succeeded: ["Selesai", "good"],
  failed: ["Gagal", "bad"],
  hold: ["Ditahan", "warn"],
  cancelled: ["Dibatalkan", "plain"],
};
export const taskStatusLabel = (status: string) => translate(TASK_STATUS[status]?.[0] ?? status);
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
