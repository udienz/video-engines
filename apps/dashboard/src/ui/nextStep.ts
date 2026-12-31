import type { Schemas } from "../api/client";
import { translate } from "./i18n";
import { kindLabel } from "./studioLabels";
import { reasonText } from "./visual-assets/api";

/** Studio still looks for the model; the owner has nothing to do. */
const MODEL_ON_ITS_WAY = new Set(["no_compatible_asset", "catalog_model_importing", "model_optimizing", "model_checking", "model_generating"]);

type HoldHelp = Schemas["HoldHelp"];

/** What a held task means and what to do, in the owner's language. The server owns the words. */
export const holdText = (help: HoldHelp) => `${translate(help.meaning)} ${translate(help.action)}`;

/** Who the Video waits for now. */
export type Waiting = "owner" | "runner" | "system" | "none";

/** What the owner can do about it. Studio buttons on the Studio page, links elsewhere. */
export type Action =
  | "refresh"
  | "open_audit"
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
  | "open_publish"
  | "open_visuals"
  | "open_production_settings"
  | "open_publication_settings"
  | "open_corrections"
  | "open_documents";

export interface NextStep {
  /** One sentence: what is happening now and what comes next. */
  now: string;
  waiting: Waiting;
  actions: Action[];
  /** The page that solves the cause, when the server names one. */
  link?: { href: string; label: string };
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
  /** Newest task per kind decides the step; an earlier one a later task replaced is history. */
  tasks: { kind: string; status: string; hold_reason?: string | null; hold_help?: HoldHelp | null; over_limit?: boolean; superseded?: boolean }[];
  /** The latest package's production, or null before any package reached the engine. */
  engine: EngineState | null;
  /** Where the Video stops: "ready" (the owner publishes). "publish" only appears on Videos made before 2026-12-16; nothing uploads by itself. */
  stopAt?: "ready" | "publish";
  /** A destination of the Video's brand uploads privately without approval (auto_private). */
  autoPrivate?: boolean;
  /** The script of the current revision passed by itself, so the owner may still ask for changes. */
  scriptAuto?: boolean;
  /** The script of the current revision is approved, by the owner or by the automatic gate. */
  scriptApproved?: boolean;
  ownerRejected?: boolean;
  gateFailure?: string | null;
  targetPlatformConflict?: boolean;
  /** Editorial documents the failed pre-handoff gate named, so the owner knows what to supply. */
  documentGaps?: string[];
  missingFields?: string;
  /** The server holds the package of an approved script until its drawings and models are made. */
  makingVisuals?: boolean;
  /** Required visuals of the current revision that no approved asset satisfies yet. */
  visualWait?: { concept: string; reason: string; demandId: string | null }[];
}

export const WAITING_LABEL: Record<Waiting, string> = {
  owner: "Anda",
  runner: "Penulis video",
  system: "Video Engines",
  none: "Tidak ada",
};
export const waitingLabel = (waiting: Waiting) => translate(WAITING_LABEL[waiting]);

const OPEN = ["queued", "claimed"];

/** What a Video that passed QC waits for: the owner, always (2026-12-16). */
function awaiting(place: string, video?: VideoState): NextStep {
  if (video?.studio) {
    return {
      now: translate("Siap terbit: Video lolos QC dan menunggu keputusan publikasi Anda di {place}. Hanya langkah ini yang menunggu Anda.", { place }),
      waiting: "owner",
      actions: ["open_publish"],
    };
  }
  return { now: translate("Video lolos QC dan menunggu keputusan publikasi Anda di {place}.", { place }), waiting: "owner", actions: ["open_publish"] };
}

/** `place` is where the owner decides publication: Studio's Terbit tab, or the QC menu for Git Videos. */
function production(engine: EngineState | null, place: string, video?: VideoState): NextStep {
  if (!engine) {
    return { now: translate("Penerimaan paket belum tercatat. Muat ulang status. Jika tetap kosong, minta administrator memeriksa pengiriman dengan ID video ini."), waiting: "system", actions: ["refresh", "open_audit"] };
  }
  const publication = engine.stages?.publication ?? "none";
  switch (engine.status) {
    case "accepted":
      return { now: translate("Paket diterima Video Engines dan menunggu worker render mengambilnya."), waiting: "system", actions: ["open_job"] };
    case "in_progress":
      return engine.stage === "checking" || engine.stages?.render === "done"
        ? { now: translate("Video selesai dirender dan sedang diperiksa QC."), waiting: "system", actions: ["open_job"] }
        : { now: translate("Video sedang dibuat: narasi, lalu render gambar."), waiting: "system", actions: ["open_job"] };
    case "hold":
      return { now: translate("Produksi ditahan dan menunggu Anda. Buka job untuk melihat penyebabnya. Coba lagi hanya jika tindakan itu tersedia setelah penyebabnya diatasi."), waiting: "owner", actions: ["open_job"] };
    case "failed":
      return { now: translate("Produksi gagal. Buka job untuk melihat penyebab dan opsi pemulihan. Studio tidak dapat mengulang task produksi."), waiting: "owner", actions: ["open_job"] };
    case "cancelled":
      return { now: translate("Produksi dibatalkan. Tidak ada langkah lagi untuk paket ini."), waiting: "none", actions: ["open_job"] };
    case "awaiting_approval":
      return awaiting(place, video);
    case "done":
      break;
    default:
      return { now: translate("Status produksi: {status}.", { status: engine.status }), waiting: "system", actions: ["open_job"] };
  }
  switch (publication) {
    case "queued":
    case "uploading":
    case "retrying":
      return { now: translate("Video disetujui dan sedang diunggah."), waiting: "system", actions: ["open_publish"] };
    case "published":
      return { now: translate("Video sudah terbit. Tautannya ada di {place}.", { place }), waiting: "none", actions: ["open_publish"] };
    case "failed":
      return { now: translate("Unggahan gagal. Ulangi atau periksa kanal dari {place}.", { place }), waiting: "owner", actions: ["open_publish"] };
    default:
      return { now: translate("Video disetujui tetapi belum diserahkan ke publikasi. Serahkan dari {place}.", { place }), waiting: "owner", actions: ["open_publish"] };
  }
}

const HOLD_HELP: Record<string, string> = {
  "studio.brand_mismatch": "Merek paket berbeda dari format. Pilih format yang sesuai di Ringkasan.",
  "studio.package_assets_invalid": "Berkas paket tidak sesuai. Periksa aset dan naskah narasi.",
  "studio.animation_template_unavailable": "Worker animasi online belum mengiklankan template ini. Tunggu worker yang mendukung template tersebut, lalu susun ulang paket.",
  "studio.render_bundle_invalid": "Render bundle ditolak sebelum dikirim karena ada adegan yang tidak bisa digambar (lihat adegan yang disebut di rincian). Susun ulang paket; adegan tanpa gambar digambar dari storyboard compose.",
  "render.bundle_invalid": "Renderer menolak bundel. Rincian penolakan ada di percobaan task render; susun ulang paket setelah penyebabnya diperbaiki.",
  "studio.credential_missing": "Kredensial pengiriman tidak tersedia. Minta administrator memulihkannya.",
  "studio.animation_workflow_unavailable": "Alur produksi gaya ini belum terpasang. Minta administrator menerbitkan workflow-nya, lalu susun ulang paket.",
  "studio.narration_mismatch": "Naskah narasi tidak lagi cocok dengan naskah Video. Perbaiki naskahnya, lalu susun ulang paket; naskah yang sudah ada dipakai lagi.",
  "gate.pre_handoff_failed": "Pemeriksaan paket gagal. Perbaiki berkas atau data editorial yang tercantum.",
  "intake.rejected": "Video Engines menolak paket. Periksa kesalahan pengiriman di Ringkasan.",
};

/**
 * Holds the owner answers by correcting the Video itself, in "Gaya dan tujuan" on the Produksi tab.
 * The Video keeps its script, narration, and assets: only the style or the targets change.
 */
const CORRECTABLE: Record<string, string> = {
  "studio.animation_2d_disabled": "Animasi 2D sedang dimatikan, jadi gaya itu tidak bisa digambar. Pilih gaya lain yang tersedia untuk Video ini.",
  "studio.animation_bundle_incompatible": "Bundel animasi tidak cocok dengan gaya Video ini. Pilih gaya yang sesuai dengan bundel yang sudah ada.",
};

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
  if (status === "rejected" && video.studio && video.ownerRejected) {
    return {
      now: translate("Video ditolak. Lihat alasan di Ringkasan, lalu kirim catatan revisi untuk ditinjau ulang."),
      waiting: "owner",
      actions: ["request_changes"],
    };
  }
  if (status === "rejected") {
    return { now: translate("Video ini ditolak atau dihentikan. Tidak ada langkah lagi."), waiting: "none", actions: [] };
  }
  if (status === "superseded") {
    return { now: translate("Video ini sudah digantikan revisi lain. Tidak ada langkah lagi."), waiting: "none", actions: [] };
  }
  if (!video.studio) {
    // A Video imported from the old Git catalogue is an archive: nothing can be changed.
    if (video.engine) return production(video.engine, translate("menu QC & Approval"));
    return {
      now: translate("Video arsip dari katalog Git lama. Hanya bisa dibaca."),
      waiting: "none",
      actions: [],
    };
  }
  // Only the newest task of each kind can ask the owner for something: a hold that a later task of
  // the same kind replaced is history, and pointing at it sends the owner to redo finished work.
  const newest = new Map<string, VideoState["tasks"][number]>();
  for (const task of video.tasks) newest.set(task.kind, task);
  const held = [...newest.values()].find((t) => t.status === "hold" && !t.superseded);
  if (held) {
    const { hold_help: help, hold_reason: reason } = held;
    const link = help?.link && help.link_label ? { href: help.link, label: translate(help.link_label) } : undefined;
    return {
      now: [
        translate('Task "{task}" tertahan.', { task: kindLabel(held.kind) }),
        help ? holdText(help) : translate("Penyebab tidak tercatat."),
        reason?.trim() ? translate("Rincian: {reason}", { reason: reason.trim() }) : "",
      ].filter(Boolean).join(" "),
      waiting: "owner",
      actions: ["retry_task", "open_tasks"],
      ...(link && { link }),
    };
  }
  if (status === "revision_required") {
    const revision = [...video.tasks].reverse().find((t) => t.kind === "revise");
    if (revision?.status === "cancelled") {
      return {
        now: translate("Revisi dibatalkan. Kirim catatan baru untuk melanjutkan revisi tanpa menghapus riwayat sebelumnya."),
        waiting: "owner",
        actions: ["request_changes", "open_tasks"],
      };
    }
    if (revision?.status === "failed") {
      return {
        now: translate("Revisi gagal. {reason} Kirim catatan perbaikan untuk membuat revisi baru.", {
          reason: revision.hold_reason || translate("Periksa log penulis video."),
        }),
        waiting: "owner",
        actions: ["request_changes", "open_tasks"],
      };
    }
  }
  if (video.shadow && status === "in_review") {
    return {
      now: translate("Video shadow: dibuat jadwal uji hanya untuk dibandingkan dengan scheduler lama, jadi tidak pernah dikirim. Jadikan video nyata bila Anda ingin memproduksinya."),
      waiting: "owner",
      actions: ["promote"],
    };
  }
  const waitingVisuals = video.visualWait ?? [];
  const missing = waitingVisuals.map((item) => `${item.concept} (${reasonText(item.reason)})`).join("; ");
  if (status === "in_review" && video.pendingGate === "script_review") {
    const still = waitingVisuals.length
      ? translate(" Setelah disetujui, paket masih menunggu aset visual: {list}.", {
          list: missing,
        })
      : "";
    return {
      now:
        translate("Naskah menunggu persetujuan Anda. Baca tab Naskah dan Storyboard, lalu putuskan; menyetujui langsung menyusun paket.") +
        still,
      waiting: "owner",
      actions: [...(waitingVisuals.length ? (["open_visuals"] as Action[]) : []), "approve_script", "request_changes", "reject_script"],
    };
  }
  if (waitingVisuals.length && (status === "approved" || status === "in_review")) {
    // An automatic gate leaves the Video in review while the package waits, so both statuses mean
    // the same thing to the owner: the script is done and a visual is missing.
    if (waitingVisuals.every((item) => MODEL_ON_ITS_WAY.has(item.reason))) {
      return {
        now: translate("Studio sedang menyiapkan model 3D: {list}. Paket disusun sendiri sesudahnya; tanpa model, scene memakai gambar.", { list: missing }),
        waiting: "system",
        actions: ["open_visuals", "open_tasks"],
      };
    }
    return {
      now: translate("Paket menunggu aset visual: {list}. Buka tab Visual untuk melihat permintaan asetnya; memenuhinya menyusun paket sendiri.", { list: missing }),
      waiting: "owner",
      actions: ["open_visuals", "open_tasks"],
    };
  }
  if (video.pendingGate === "pre_handoff") {
    return {
      now: translate("Paket lolos gerbang editorial dan menunggu persetujuan pengiriman Anda ke Video Engines."),
      waiting: "owner",
      actions: ["approve_handoff", "reject_handoff"],
    };
  }
  const active = [...video.tasks].reverse().find((t) => OPEN.includes(t.status));
  if (active?.over_limit) {
    return {
      now: translate('"{task}" menunggu karena batas biaya atau token AI tercapai. Buka tab Task untuk mengubah batasnya.', { task: kindLabel(active.kind) }),
      waiting: "owner",
      actions: ["open_tasks"],
    };
  }
  if (active) {
    return {
      now:
        active.status === "claimed"
          ? translate('"{task}" sedang dikerjakan penulis video.', { task: kindLabel(active.kind) })
          : translate('"{task}" antre; penulis video akan mengambilnya.', { task: kindLabel(active.kind) }),
      waiting: "runner",
      actions: ["open_tasks"],
    };
  }
  if (video.makingVisuals) {
    return {
      now: translate("Studio sedang menyiapkan gambar dan model untuk adegan. Paket disusun sendiri sesudahnya; Anda tidak perlu melakukan apa pun."),
      waiting: "system",
      actions: ["open_visuals"],
    };
  }
  switch (status) {
    case "draft":
      return { now: translate("Draf ini belum memiliki task aktif. Periksa riwayat dan laporkan ID video kepada administrator."), waiting: "owner", actions: ["open_tasks", "open_audit"] };
    case "in_review":
    case "revision_required":
      if (video.scriptApproved) {
        return {
          now: translate("Naskah sudah disetujui tetapi belum ada paket untuk Video ini. Susun paket untuk melanjutkan; naskah dan aset yang ada dipakai lagi."),
          waiting: "owner",
          actions: ["repackage", "open_tasks"],
        };
      }
      return { now: translate("Tidak ada revisi aktif atau tindakan yang tersedia. Periksa riwayat dan laporkan ID video kepada administrator."), waiting: "owner", actions: ["open_tasks", "open_audit"] };
    case "approved":
      return { now: translate("Naskah disetujui, tetapi tidak ada paket yang sedang disusun. Susun paket ulang."), waiting: "owner", actions: ["repackage"] };
    case "on_hold":
      if (video.missingFields) {
        return {
          now: translate("Paket belum lengkap. Kolom yang perlu diperbaiki: {fields}. Minta pengelola melengkapi data topik atau metadata publikasi, lalu susun ulang paket.", { fields: video.missingFields }),
          waiting: "owner",
          actions: ["repackage", "open_audit"],
        };
      }
      if (video.gateFailure === "intake.rejected" && video.targetPlatformConflict) {
        return {
          now: translate("Target platform paket tidak valid. Koreksi tujuan Video ini di tab Produksi (bagian Gaya dan tujuan), lalu susun ulang paket. Jangan mengganti kanal tanpa persetujuan."),
          waiting: "owner",
          actions: ["open_corrections", "open_publication_settings", "repackage"],
        };
      }
      if (video.gateFailure?.startsWith("destination.")) {
        return {
          now: translate("Paket ditahan ({reason}). Periksa platform dan brand di Ringkasan. Koreksi tujuan Video ini di tab Produksi, atau minta administrator menyiapkan tujuan publikasi, lalu susun ulang.", { reason: video.gateFailure ?? "" }),
          waiting: "owner",
          actions: ["open_corrections", "repackage"],
        };
      }
      if (video.gateFailure === "studio.visuals_pending") {
        return {
          now: translate("Visual yang dibekukan paket ini belum siap. Periksa tab Visual, lengkapi requirement-nya, lalu susun ulang paket."),
          waiting: "owner",
          actions: ["open_visuals", "repackage"],
        };
      }
      if (video.documentGaps?.length) {
        return {
          now: translate("Paket ditahan karena berkas editorial belum lengkap: {files}. Lengkapi di tab Produksi (bagian Berkas editorial); paket disusun ulang sendiri setelah berkasnya benar, dengan naskah, suara, dan aset yang sudah ada.", { files: video.documentGaps.join(", ") }),
          waiting: "owner",
          actions: ["open_documents", "repackage"],
        };
      }
      if (CORRECTABLE[video.gateFailure ?? ""]) {
        return {
          now: translate("Paket ditahan. {help} {reason}. Susun ulang paket setelah koreksinya; naskah, suara, dan aset yang sudah ada dipakai lagi.", { help: translate(CORRECTABLE[video.gateFailure ?? ""] ?? ""), reason: video.gateFailure ?? "" }),
          waiting: "owner",
          actions: ["open_corrections", "repackage"],
        };
      }
      return {
        now: translate("Paket ditahan. {help} {reason} Susun ulang setelah penyebabnya teratasi.", {
          help: translate(HOLD_HELP[video.gateFailure ?? ""] ?? "Periksa log pengiriman dan data paket."),
          reason: video.gateFailure || translate("Penyebab tidak tercatat."),
        }),
        waiting: "owner",
        actions: ["repackage"],
      };
    case "approved_for_handoff":
      return production(video.engine, translate("tab Terbitkan"), video);
    default:
      return { now: translate("Status editorial: {status}.", { status: status ?? translate("belum ada") }), waiting: "none", actions: [] };
  }
}

type Detail = Schemas["StudioVideoDetail"];
type Package = { status: string; stages?: Record<string, string> | null };

/** The state of a Studio Video, from its detail. */
export function fromStudio(video: Detail): VideoState {
  const packages = ((video.production?.packages ?? []) as Package[]).filter(Boolean);
  const latest = packages[packages.length - 1];
  const rejected = video.gates.find((g) => g.video_revision === video.video_revision && g.status === "rejected");
  return {
    ownerRejected: !!rejected?.decided_by && rejected.decided_by !== "studio-policy",
    gateFailure: rejected?.reason,
    targetPlatformConflict: rejected?.problems?.some((p) => p.includes("intake.contract_invalid (package.target_platforms")),
    documentGaps: rejected?.document_gaps ?? [],
    missingFields: rejected?.problems?.find((p) => p.startsWith("handoff_fields: "))?.slice("handoff_fields: ".length),
    studio: video.owner === "studio",
    makingVisuals: video.progress?.step === "visual" && video.progress.state === "working",
    editorialStatus: video.editorial_status,
    shadow: video.shadow,
    pendingGate:
      video.gates.find((g) => g.status === "pending" && g.video_revision === video.video_revision)?.gate ?? null,
    tasks: video.tasks,
    engine: latest ? { status: latest.status, stages: latest.stages } : null,
    stopAt: video.stop_at,
    autoPrivate: video.auto_private,
    visualWait: (video.visual_wait ?? []).map((item) => ({
      concept: item.concept,
      reason: item.reason,
      demandId: item.demand_id ?? null,
    })),
    scriptAuto: video.gates.some(
      (g) => g.gate === "script_review" && g.status === "auto" && g.video_revision === video.video_revision,
    ),
    scriptApproved: video.gates.some(
      (g) =>
        g.gate === "script_review" &&
        ["approved", "auto"].includes(g.status) &&
        g.video_revision === video.video_revision,
    ),
  };
}
