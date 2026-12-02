import type { Schemas } from "../api/client";

/** Colors only repeat what a word already says. */
export type Tone = "good" | "busy" | "warn" | "bad" | "plain";

const STATES: Record<string, [string, Tone]> = {
  PENDING: ["Menunggu", "plain"],
  READY: ["Siap", "plain"],
  DISPATCHED: ["Dikirim", "busy"],
  CLAIMED: ["Diambil", "busy"],
  RUNNING: ["Berjalan", "busy"],
  RETRY_WAIT: ["Menunggu ulang", "warn"],
  CANCEL_REQUESTED: ["Pembatalan diminta", "warn"],
  SUCCEEDED: ["Selesai", "good"],
  FAILED: ["Gagal", "bad"],
  CANCELLED: ["Dibatalkan", "plain"],
  HOLD: ["HOLD", "warn"],
  BLOCKED: ["Terblokir", "warn"],
  FENCED: ["Digantikan", "plain"],
  TIMED_OUT: ["Waktu habis", "bad"],
  PASS: ["Lolos", "good"],
  FAIL: ["Gagal", "bad"],
  APPROVED: ["Disetujui", "good"],
  REJECTED: ["Ditolak", "bad"],
  ONLINE: ["Online", "good"],
  OFFLINE: ["Offline", "plain"],
  REGISTERED: ["Terdaftar", "plain"],
  DRAINING: ["Menguras antrean", "warn"],
  DISABLED: ["Nonaktif", "plain"],
  disabled: ["Nonaktif", "plain"],
  ready: ["Siap", "good"],
  credential_rejected: ["Kredensial ditolak platform", "bad"],
  UPLOADING: ["Mengunggah", "busy"],
  PUBLISHED: ["Terunggah", "good"],
  SET: ["Terpasang", "good"],
  credential_missing: ["Kredensial belum ada", "warn"],
  PROMOTED: ["Tersimpan", "good"],
  VALIDATED: ["Tervalidasi", "busy"],
  INVALID: ["Tidak valid", "bad"],
};

export const stateLabel = (state: string) => STATES[state]?.[0] ?? state;
export const stateTone = (state: string): Tone => STATES[state]?.[1] ?? "plain";

const REASONS: Record<string, string> = {
  "retry.exhausted": "Percobaan ulang habis",
  "task.timeout": "Melewati batas waktu",
  "timeout.unconfigured": "Batas waktu belum dikonfigurasi",
  "input.unresolved": "Input tidak punya satu sumber",
  "lease.expired": "Worker berhenti melapor",
  "scheduling.no_eligible_worker": "Tidak ada worker yang memenuhi syarat",
  "definition.projection_unavailable": "Definisi workflow sedang dibangun ulang",
  "destination.unresolved": "Belum ada tujuan publikasi untuk platform dan brand paket ini",
  "destination.disabled": "Tujuan publikasi nonaktif",
  "destination.credential_missing": "Tujuan publikasi belum punya kredensial",
  "credential.rejected": "Platform menolak kredensial; sambungkan ulang",
  "publish.credential_missing": "Kredensial tujuan atau klien OAuth belum lengkap",
  "publish.network": "Jaringan ke platform terputus",
  "publish.platform_unavailable": "Platform sedang tidak melayani",
  "publish.quota_exceeded": "Kuota upload platform habis",
  "publish.forbidden": "Platform melarang upload ke kanal ini",
  "publish.invalid_request": "Platform menolak metadata video",
  "publish.token_refused": "Platform menolak penukaran token",
  "publish.client_rejected": "Client ID atau secret OAuth ditolak",
  "publish.upload_interrupted": "Upload terputus; periksa kanal sebelum mengulang",
  "publish.artifact_unreadable": "Berkas video tidak bisa dibaca",
  "publish.schedule_passed": "Waktu tayang yang dipilih sudah lewat; ulangi dengan waktu baru",
  "publish.thumbnail_not_ready": "Video belum selesai diproses, thumbnail belum bisa dipasang",
  "publish.thumbnail_forbidden": "Platform melarang pemasangan thumbnail untuk kanal ini",
  "publish.thumbnail_refused": "Platform menolak gambar thumbnail",
  "publish.error": "Kesalahan tak terduga saat upload",
  "destination.brand_unknown": "Paket tidak menyebut brand, jadi tujuan publikasi tidak bisa dipilih",
};

/** The words for a reason code, or the code itself when there are none. */
export const reasonLabel = (code: string | null | undefined) =>
  code ? (REASONS[code] ?? code) : "Alasan tidak tercatat";

export const HOLD_ACTION = "Perbaiki penyebabnya, lalu ulangi atau batalkan task.";

export function nodeLabel(nodeId: string): string {
  if (nodeId === "qc" || nodeId === "tts") return nodeId.toUpperCase();
  const words = nodeId.replaceAll(/[-_]+/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const CAPABILITIES: Record<string, string> = {
  "media.transcode": "Transcode",
  "media.qc": "QC",
  "ffmpeg.software": "FFmpeg CPU",
  "ffmpeg.vaapi": "FFmpeg VA-API",
  "test.echo": "Echo",
};

export const capabilityLabel = (name: string) => CAPABILITIES[name] ?? name;

export const jobRef = (item: { package_id: string | null; id: string }) =>
  item.package_id ?? `JOB-${item.id.slice(0, 8)}`;

/** Waiting for the owner: no handoff, and the latest decision is not a rejection. */
export const waiting = (review: Schemas["Review"]) =>
  review.publications.length === 0 && review.decisions[0]?.decision !== "REJECTED";

type Event = Schemas["AuditEvent"];

/** A sentence for the events an owner follows; other events keep their action code. */
export function describeEvent(event: Event): { text: string; icon: string; tone: Tone } | null {
  const after = (event.after ?? {}) as Record<string, unknown>;
  const task = event.node_id ? nodeLabel(event.node_id) : "";
  switch (event.action) {
    case "workflow_instance.create":
      return { text: `Job baru dibuat: ${event.title ?? ""}`, icon: "layers", tone: "plain" };
    case "intake.accepted":
      return { text: "Paket editorial diterima", icon: "doc", tone: "good" };
    case "intake.rejected":
      return {
        text: `Paket editorial ditolak: ${event.reason_code ?? ""}`,
        icon: "warning",
        tone: "bad",
      };
    case "task.transition":
      if (after.state === "RUNNING") {
        return { text: `Task ${task} dimulai`, icon: "gear", tone: "plain" };
      }
      if (after.state === "SUCCEEDED") {
        return { text: `Task ${task} selesai`, icon: "check", tone: "good" };
      }
      if (after.state === "HOLD") {
        return {
          text: `Task ${task} di-HOLD: ${reasonLabel(event.reason_code)}`,
          icon: "pause",
          tone: "warn",
        };
      }
      return null;
    case "qc.recorded":
      return after.verdict === "PASS"
        ? { text: "QC lolos, artifact siap ditinjau", icon: "shield", tone: "good" }
        : { text: "QC gagal", icon: "shield", tone: "bad" };
    case "approval.decided":
      return {
        text: `Approval ${stateLabel(String(after.decision)).toLowerCase()} untuk ${String(after.destination)}`,
        icon: "user",
        tone: after.decision === "APPROVED" ? "good" : "bad",
      };
    case "publication.handoff":
      return {
        text: `Diserahkan ke publikasi: ${String(after.destination)}`,
        icon: "check",
        tone: "good",
      };
    case "worker.enrolled":
      return { text: "Worker didaftarkan", icon: "server", tone: "plain" };
    case "workflow.publish":
      return { text: "Versi workflow diterbitkan", icon: "graph", tone: "plain" };
    default:
      return null;
  }
}
