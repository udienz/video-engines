import type { Schemas } from "../api/client";
import { kindLabel } from "./studioLabels";

/** Who the Video waits for now. "editorial" is the Git catalog in video-editorial. */
export type Waiting = "owner" | "runner" | "system" | "editorial" | "none";

/** What the owner can do about it. Studio buttons on the Studio page, links elsewhere. */
export type Action =
  | "promote"
  | "approve_script"
  | "request_changes"
  | "reject_script"
  | "approve_handoff"
  | "reject_handoff"
  | "retry_task"
  | "repackage"
  | "open_tasks"
  | "open_job"
  | "open_publish";

export interface NextStep {
  /** One sentence: what is happening now and what comes next. */
  now: string;
  waiting: Waiting;
  actions: Action[];
}

/** Where production stands, as intake reports it (same shape for Studio and the inventory). */
export interface EngineState {
  status: string;
  stage?: string | null;
  stages?: Record<string, string> | null;
}

export interface VideoState {
  /** Studio owns the Video, so its actions are on the Studio page. */
  studio: boolean;
  editorialStatus: string | null;
  shadow: boolean;
  /** The gate of the current revision that waits for the owner, if any. */
  pendingGate: string | null;
  tasks: { kind: string; status: string; hold_reason?: string | null }[];
  /** The latest package's production, or null before any package reached the engine. */
  engine: EngineState | null;
  /** Where the Video stops by itself: "publish" (automatic private upload) or "ready" (the owner publishes). */
  stopAt?: "ready" | "publish";
  /** A destination of the Video's brand uploads privately without approval (auto_private). */
  autoPrivate?: boolean;
  /** The script of the current revision passed by itself, so the owner may still ask for changes. */
  scriptAuto?: boolean;
}

export const WAITING_LABEL: Record<Waiting, string> = {
  owner: "Anda",
  runner: "Runner Studio",
  system: "Video Engines",
  editorial: "Video Editorial (Git)",
  none: "Tidak ada",
};

const OPEN = ["queued", "claimed"];

/** What a Video that passed QC waits for: the owner, or the automatic private upload. */
function awaiting(place: string, video?: VideoState): NextStep {
  if (video?.stopAt === "publish" && video.autoPrivate) {
    return {
      now: "Video lolos QC dan diunggah sebagai privat secara otomatis, tanpa persetujuan Anda. Membuatnya publik tetap keputusan Anda.",
      waiting: "system",
      actions: ["open_publish"],
    };
  }
  if (video?.stopAt === "publish") {
    return {
      now: `Siap terbit, menunggu persetujuan: unggah privat otomatis belum menyala untuk brand ini, jadi Video menunggu keputusan Anda di ${place}. Nyalakan di Pengaturan, Publikasi bila ingin berjalan sendiri.`,
      waiting: "owner",
      actions: ["open_publish"],
    };
  }
  if (video?.studio) {
    return {
      now: `Siap terbit: Video lolos QC dan menunggu keputusan publikasi Anda di ${place}. Hanya langkah ini yang menunggu Anda.`,
      waiting: "owner",
      actions: ["open_publish"],
    };
  }
  return { now: `Video lolos QC dan menunggu keputusan publikasi Anda di ${place}.`, waiting: "owner", actions: ["open_publish"] };
}

/** `place` is where the owner decides publication: Studio's Terbit tab, or the QC menu for Git Videos. */
function production(engine: EngineState | null, place: string, video?: VideoState): NextStep {
  if (!engine) {
    return { now: "Paket sudah dikirim; Video Engines belum mencatat penerimaannya.", waiting: "system", actions: [] };
  }
  const publication = engine.stages?.publication ?? "none";
  switch (engine.status) {
    case "accepted":
      return { now: "Paket diterima Video Engines dan menunggu worker render mengambilnya.", waiting: "system", actions: ["open_job"] };
    case "in_progress":
      return engine.stage === "checking" || engine.stages?.render === "done"
        ? { now: "Video selesai dirender dan sedang diperiksa QC.", waiting: "system", actions: ["open_job"] }
        : { now: "Video sedang dibuat: narasi, lalu render gambar.", waiting: "system", actions: ["open_job"] };
    case "hold":
      return { now: "Produksi ditahan dan menunggu Anda. Buka job untuk melihat alasannya dan mencoba lagi.", waiting: "owner", actions: ["open_job"] };
    case "failed":
      return { now: "Produksi gagal. Buka job untuk melihat alasannya.", waiting: "owner", actions: ["open_job"] };
    case "cancelled":
      return { now: "Produksi dibatalkan. Tidak ada langkah lagi untuk paket ini.", waiting: "none", actions: ["open_job"] };
    case "awaiting_approval":
      return awaiting(place, video);
    case "done":
      break;
    default:
      return { now: `Status produksi: ${engine.status}.`, waiting: "system", actions: ["open_job"] };
  }
  switch (publication) {
    case "queued":
    case "uploading":
    case "retrying":
      return { now: "Video disetujui dan sedang diunggah.", waiting: "system", actions: ["open_publish"] };
    case "published":
      return { now: `Video sudah terbit. Tautannya ada di ${place}.`, waiting: "none", actions: ["open_publish"] };
    case "failed":
      return { now: `Unggahan gagal. Ulangi atau periksa kanal dari ${place}.`, waiting: "owner", actions: ["open_publish"] };
    default:
      return { now: `Video disetujui tetapi belum diserahkan ke publikasi. Serahkan dari ${place}.`, waiting: "owner", actions: ["open_publish"] };
  }
}

const AFTER_AUTO = ["approved", "approved_for_handoff", "on_hold"];

/** The next step of a Video, from its state. Pure: the same state always gives the same answer. */
export function nextStep(video: VideoState): NextStep {
  const step = baseStep(video);
  // A script that passed by itself can still be sent back until the Video is published.
  const published = video.engine?.stages?.publication === "published";
  if (video.studio && video.scriptAuto && AFTER_AUTO.includes(video.editorialStatus ?? "") && !published) {
    return { ...step, actions: [...step.actions, "request_changes"] };
  }
  return step;
}

function baseStep(video: VideoState): NextStep {
  const status = video.editorialStatus;
  if (status === "rejected") {
    return { now: "Video ini ditolak atau dihentikan. Tidak ada langkah lagi.", waiting: "none", actions: [] };
  }
  if (status === "superseded") {
    return { now: "Video ini sudah digantikan revisi lain. Tidak ada langkah lagi.", waiting: "none", actions: [] };
  }
  if (!video.studio) {
    // A Git Video moves in video-editorial until its package reaches the engine.
    if (video.engine) return production(video.engine, "menu QC & Approval");
    return {
      now:
        status === "approved_for_handoff"
          ? "Paket siap dikirim dari Video Editorial (Git); engine belum menerimanya."
          : "Video ini dikerjakan di repositori video-editorial (Git), bukan di Studio: naskah dan paket disiapkan di sana. Untuk mengerjakannya dari dashboard, adopsi ke Studio dulu (perintah legacy adopt).",
      waiting: "editorial",
      actions: [],
    };
  }
  const held = video.tasks.find((t) => t.status === "hold");
  if (held) {
    return {
      now: `Task "${kindLabel(held.kind)}" ditahan${held.hold_reason ? `: ${held.hold_reason}` : ""}. Coba lagi setelah penyebabnya beres, atau batalkan.`,
      waiting: "owner",
      actions: ["retry_task", "open_tasks"],
    };
  }
  if (video.shadow && status === "in_review") {
    return {
      now: "Video shadow: dibuat jadwal uji hanya untuk dibandingkan dengan scheduler lama, jadi tidak pernah dikirim. Jadikan video nyata bila Anda ingin memproduksinya.",
      waiting: "owner",
      actions: ["promote"],
    };
  }
  if (status === "in_review" && video.pendingGate === "script_review") {
    return {
      now: "Naskah menunggu persetujuan Anda. Baca tab Naskah dan Storyboard, lalu putuskan; menyetujui langsung menyusun paket.",
      waiting: "owner",
      actions: ["approve_script", "request_changes", "reject_script"],
    };
  }
  if (video.pendingGate === "pre_handoff") {
    return {
      now: "Paket lolos gerbang editorial dan menunggu persetujuan pengiriman Anda ke Video Engines.",
      waiting: "owner",
      actions: ["approve_handoff", "reject_handoff"],
    };
  }
  const active = [...video.tasks].reverse().find((t) => OPEN.includes(t.status));
  if (active) {
    return {
      now:
        active.status === "claimed"
          ? `"${kindLabel(active.kind)}" sedang dikerjakan runner Studio.`
          : `"${kindLabel(active.kind)}" antre; runner Studio akan mengambilnya.`,
      waiting: "runner",
      actions: ["open_tasks"],
    };
  }
  switch (status) {
    case "draft":
      return { now: "Video masih draf dan belum ada task yang menulis naskahnya.", waiting: "owner", actions: ["open_tasks"] };
    case "in_review":
    case "revision_required":
      return { now: "Naskah menunggu revisi, tetapi tidak ada task yang mengerjakannya. Periksa tab Task.", waiting: "owner", actions: ["open_tasks"] };
    case "approved":
      return { now: "Naskah disetujui, tetapi tidak ada paket yang sedang disusun. Susun paket ulang.", waiting: "owner", actions: ["repackage"] };
    case "on_hold":
      return {
        now: "Video ditahan: paket tidak lolos gerbang atau tidak diterima engine. Lihat alasannya di Ringkasan, lalu susun paket ulang.",
        waiting: "owner",
        actions: ["repackage"],
      };
    case "approved_for_handoff":
      return production(video.engine, "tab Terbit", video);
    default:
      return { now: `Status editorial: ${status ?? "belum ada"}.`, waiting: "none", actions: [] };
  }
}

type Detail = Schemas["StudioVideoDetail"];
type Package = { status: string; stages?: Record<string, string> | null };

/** The state of a Studio Video, from its detail. */
export function fromStudio(video: Detail): VideoState {
  const packages = ((video.production?.packages ?? []) as Package[]).filter(Boolean);
  const latest = packages[packages.length - 1];
  return {
    studio: video.owner !== "git",
    editorialStatus: video.editorial_status,
    shadow: video.shadow,
    pendingGate:
      video.gates.find((g) => g.status === "pending" && g.video_revision === video.video_revision)?.gate ?? null,
    tasks: video.tasks,
    engine: latest ? { status: latest.status, stages: latest.stages } : null,
    stopAt: video.stop_at,
    autoPrivate: video.auto_private,
    scriptAuto: video.gates.some(
      (g) => g.gate === "script_review" && g.status === "auto" && g.video_revision === video.video_revision,
    ),
  };
}
