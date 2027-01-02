import type { Schemas } from "../api/client";
import { translate } from "./i18n";

/** Colors only repeat what a word already says. */
export type Tone = "good" | "busy" | "warn" | "bad" | "plain";

const STATES: Record<string, [string, Tone]> = {
  PENDING: ["Menunggu", "plain"],
  READY: ["Siap", "plain"],
  DISPATCHED: ["Dikirim", "busy"],
  CLAIMED: ["Diambil", "busy"],
  RUNNING: ["Berjalan", "busy"],
  RETRY_WAIT: ["Dicoba ulang otomatis", "busy"],
  CANCEL_REQUESTED: ["Pembatalan diminta", "warn"],
  SUCCEEDED: ["Selesai", "good"],
  FAILED: ["Gagal", "bad"],
  CANCELLED: ["Dibatalkan", "plain"],
  HOLD: ["Perlu tindakan", "warn"],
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
  PROCESSING: ["Diproses platform", "busy"],
  disconnected: ["Belum tersambung", "warn"],
  rejected: ["Kredensial ditolak platform", "bad"],
  choose: ["Pilih akun", "warn"],
  expired: ["Login sudah berakhir", "bad"],
  PUBLISHED: ["Terunggah", "good"],
  UNCERTAIN: ["Belum pasti", "warn"],
  SET: ["Terpasang", "good"],
  ADDED: ["Ditambahkan", "good"],
  credential_missing: ["Kredensial belum ada", "warn"],
  zernio_not_connected: ["Zernio belum tersambung", "warn"],
  incomplete: ["Belum lengkap", "warn"],
  PROMOTED: ["Tersimpan", "good"],
  VALIDATED: ["Tervalidasi", "busy"],
  INVALID: ["Tidak valid", "bad"],
  QUARANTINED: ["Karantina", "bad"],
};

export const stateLabel = (state: string) => translate(STATES[state]?.[0] ?? state);
export const stateTone = (state: string): Tone => STATES[state]?.[1] ?? "plain";

const REASONS: Record<string, string> = {
  "retry.exhausted": "Percobaan ulang habis",
  "qc.repair": "QC meminta perbaikan; task dijalankan ulang otomatis",
  "qc.quarantined":
    "QC gagal dan perbaikan otomatis tidak berhasil; perbaiki penyebabnya lalu ulangi task yang ditahan",
  "task.timeout": "Melewati batas waktu",
  "timeout.unconfigured": "Batas waktu belum dikonfigurasi",
  "input.unresolved": "Input tidak punya satu sumber",
  "lease.expired": "Worker berhenti melapor",
  "scheduling.no_eligible_worker": "Tidak ada worker yang memenuhi syarat",
  "definition.projection_unavailable": "Definisi workflow sedang dibangun ulang",
  "destination.unresolved": "Belum ada tujuan publikasi untuk platform dan brand paket ini",
  "destination.disabled": "Tujuan publikasi nonaktif",
  "destination.credential_rejected": "Kredensial tujuan publikasi ditolak",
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
  "publish.upload_interrupted": "Upload terputus; periksa kanal dan catat hasilnya sebelum mengulang",
  "publish.artifact_unreadable": "Berkas video tidak bisa dibaca",
  "publish.schedule_passed": "Waktu tayang yang dipilih sudah lewat; ulangi dengan waktu baru",
  "publish.scope_insufficient":
    "Izin YouTube belum cukup untuk mengubah metadata; sambungkan ulang tujuan di Pengaturan > Penerbitan",
  "publish.video_not_found": "Video tidak ditemukan di kanal; mungkin sudah dihapus",
  "publish.thumbnail_not_ready": "Video belum selesai diproses, thumbnail belum bisa dipasang",
  "publish.thumbnail_forbidden":
    "Platform melarang pemasangan thumbnail untuk kanal ini; periksa verifikasi kanal",
  "publish.thumbnail_refused": "Platform menolak gambar thumbnail",
  "publish.playlist_not_found": "Playlist tidak ditemukan di kanal ini",
  "publish.error": "Kesalahan tak terduga saat upload",
  "publish.not_ready": "Platform masih menyiapkan video",
  "publish.container_gone": "Unggahan yang disiapkan sudah kedaluwarsa; diunggah ulang",
  "publish.processing_failed": "Platform gagal memproses video",
  "publish.processing_timeout": "Platform terlalu lama memproses video",
  "publish.truncated_media": "Video yang terbit di platform terpotong; hapus lalu unggah ulang",
  "publish.media_unverified": "Durasi video yang terbit belum bisa diperiksa ulang",
  "publish.outcome_unknown": "Belum diketahui apakah video sudah terbit; periksa akun sebelum mengulang",
  "publish.account_changed": "Akun yang tersambung berganti; diunggah ulang ke akun sekarang",
  "publish.account_restricted": "Platform membatasi akun ini; periksa di aplikasinya",
  "publish.caption_refused": "Platform menolak caption",
  "publish.video_refused": "Platform menolak format video",
  "destination.brand_unknown": "Paket tidak menyebut brand, jadi tujuan publikasi tidak bisa dipilih",
  "approval.qc_failed": "QC gagal; periksa temuan sebelum menyetujui atau gunakan override dengan alasan",
  "approval.qc_override_stale": "Hasil QC berubah setelah override; tinjau dan setujui ulang",
  "approval.override_reason_required": "Isi alasan untuk override QC",
  "approval.qc_override_invalid": "Override QC hanya berlaku untuk persetujuan",
  "approval.qc_override_unneeded": "QC sudah lolos; override tidak diperlukan",
  "render.too_long": "Narasi lebih panjang dari batas render. Naikkan batas durasi video panjang di Pengaturan > Video, lalu pakai Render ulang di tab Produksi Video; mengulang task ini tetap memakai batas lama.",
  "tts.engine_unavailable": "Mesin selain Libra tidak didukung. Pilih Libra; pastikan kapabilitas worker TTS tervalidasi sebelum mengulang task narasi.",
  "tts.language_unsupported": "Bahasa naskah tidak didukung model Libra. Pilih bahasa dari model yang terpasang (termasuk id atau en), periksa log worker, lalu ulangi task narasi.",
  "tts.model_mismatch": "Model task tidak cocok dengan worker Libra. Atur model ke Libra-TTS dan terbitkan versi workflow yang diperbarui sebelum mencoba lagi.",
  "tts.invalid_parameters": "Parameter task narasi tidak valid. Gunakan engine Libra, model Libra-TTS, dan suara yang didukung; periksa detail task lalu ulangi.",
};

/** The words for a reason code, or the code itself when there are none. */
export const reasonLabel = (code: string | null | undefined) =>
  translate(code ? (REASONS[code] ?? code) : "Alasan tidak tercatat");

export const HOLD_ACTION = "Perbaiki penyebabnya, lalu ulangi atau batalkan task.";

/**
 * The step that makes one declared skill requirement available, in the owner's language.
 *
 * The API answers with a stable `kind` and the exact requirement `name`; the sentence is the
 * dashboard's, so an English dashboard says what to do in English and an Indonesian one does not
 * mix languages in the same panel. The API's own wording stays in the technical `detail` line.
 */
const REQUIREMENT_STEP: Record<string, string> = {
  asset: "Setujui versi {name} yang terverifikasi dan berlisensi di Visual Asset Studio.",
  template: "Jalankan worker render yang membawa {name}.",
  runtime: "Pulihkan image worker dengan dependensi terkunci {name}.",
  capability: "Jalankan worker tepercaya yang membuktikan {name}.",
};

/** Dynamic labels are not visible to the catalog scanner. */
export const REQUIREMENT_SOURCES = Object.values(REQUIREMENT_STEP);

export const requirementRecovery = (kind: string, name: string) =>
  translate(REQUIREMENT_STEP[kind] ?? REQUIREMENT_STEP.capability, { name });

/** What an owner does about one readiness finding. A code without words keeps the API message. */
export const SKILL_FINDINGS: Record<string, string> = {
  "skill.digest_mismatch": "Impor ulang paket; byte tersimpan tidak lagi cocok dengan manifes.",
  "skill.materialize_failed": "Impor ulang paket dengan path berkas yang unik dan relatif.",
  "skill.asset_unavailable": "Setujui versi aset yang terverifikasi dan berlisensi, lalu periksa lagi.",
  "skill.asset_conflict": "Hapus berkas aset duplikat dari paket supaya versi registry yang dipakai.",
  "skill.asset_invalid": "Karantina aset itu, lalu impor ulang di Visual Asset Studio.",
  "skill.capability_missing": "Studio memeriksa ulang secara otomatis saat worker yang sesuai tersedia.",
};

export const skillFindingText = (code: string, message: string) =>
  Object.hasOwn(SKILL_FINDINGS, code) ? translate(SKILL_FINDINGS[code]) : message;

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

/** A short human group for a capability code. The exact code stays in Rincian. */
export function capabilityGroup(name: string): string {
  if (name.startsWith("media.render.animation.template.")) return "Template animasi";
  if (name === "media.render.animation") return "Render animasi";
  if (name === "media.render.3d") return "Render 3D";
  if (name === "media.render") return "Render";
  if (name === "media.qc") return "QC";
  if (name === "media.transcode") return "Transcode";
  if (name === "media.tts") return "TTS";
  if (name === "media.footage") return "Material footage";
  if (name.startsWith("ffmpeg.")) return "FFmpeg";
  return capabilityLabel(name);
}

/** "5 kapabilitas: Render · Render 3D · QC", or the count when the groups are too many. */
export function capabilitySummary(
  capabilities: { capability: string; status: string }[],
  max = 3,
): string {
  const validated = capabilities.filter((c) => c.status === "validated");
  if (validated.length === 0) return translate("Belum ada kapabilitas tervalidasi");
  const groups = new Map<string, number>();
  for (const c of validated) {
    const group = capabilityGroup(c.capability);
    groups.set(group, (groups.get(group) ?? 0) + 1);
  }
  const names = [...groups].map(([group, count]) => (count > 1 ? `${group} (${count})` : group));
  const shown = names.slice(0, max);
  const rest = names.length - shown.length;
  const more = rest > 0 ? translate(" · +{n} lagi", { n: rest }) : "";
  return translate("{n} kapabilitas: {names}", { n: validated.length, names: shown.join(" · ") }) + more;
}

export const jobRef = (item: { package_id: string | null; id: string }) =>
  item.package_id ?? `JOB-${item.id.slice(0, 8)}`;

/** Waiting for the owner: no handoff, and neither the output nor its Studio Video was rejected. */
export const waiting = (review: Schemas["Review"]) =>
  review.publications.length === 0 &&
  review.decisions[0]?.decision !== "REJECTED" &&
  review.studio_video_status !== "rejected" &&
  review.studio_video_status !== "superseded";

type Event = Schemas["AuditEvent"];

/** A sentence for the events an owner follows; other events keep their action code. */
export function describeEvent(event: Event): { text: string; icon: string; tone: Tone } | null {
  const after = (event.after ?? {}) as Record<string, unknown>;
  const task = event.node_id ? nodeLabel(event.node_id) : "";
  switch (event.action) {
    case "workflow_instance.create":
      return { text: translate("Job baru dibuat: {title}", { title: event.title ?? "" }), icon: "layers", tone: "plain" };
    case "intake.accepted":
      return { text: translate("Paket editorial diterima"), icon: "doc", tone: "good" };
    case "intake.rejected":
      return {
        text: translate("Paket editorial ditolak: {reason}", { reason: event.reason_code ?? "" }),
        icon: "warning",
        tone: "bad",
      };
    case "task.transition":
      if (after.state === "RUNNING") {
        return { text: translate("Task {task} dimulai", { task }), icon: "gear", tone: "plain" };
      }
      if (after.state === "SUCCEEDED") {
        return { text: translate("Task {task} selesai", { task }), icon: "check", tone: "good" };
      }
      if (after.state === "HOLD") {
        return {
          text: translate("Task {task} tertahan: {reason}", { task, reason: reasonLabel(event.reason_code) }),
          icon: "pause",
          tone: "warn",
        };
      }
      return null;
    case "qc.recorded":
      return after.verdict === "PASS"
        ? { text: translate("QC lolos, artifact siap ditinjau"), icon: "shield", tone: "good" }
        : { text: translate("QC gagal"), icon: "shield", tone: "bad" };
    case "approval.decided":
      return {
        text: translate("Approval {decision} untuk {destination}", {
          decision: stateLabel(String(after.decision)).toLowerCase(),
          destination: String(after.destination),
        }),
        icon: "user",
        tone: after.decision === "APPROVED" ? "good" : "bad",
      };
    case "publication.handoff":
      return {
        text: translate("Diserahkan ke publikasi: {destination}", {
          destination: String(after.destination),
        }),
        icon: "check",
        tone: "good",
      };
    case "worker.enrolled":
    case "worker.registered":
      return { text: translate("Worker didaftarkan"), icon: "server", tone: "plain" };
    case "workflow.publish":
      return { text: translate("Versi workflow diterbitkan"), icon: "graph", tone: "plain" };
    case "visual_asset.version.validated":
      return { text: translate("Versi aset lolos validasi"), icon: "shield", tone: "good" };
    case "visual_asset.version.approved":
      return { text: translate("Versi aset disetujui"), icon: "check", tone: "good" };
    case "visual_asset.changed":
      return { text: translate("Detail aset diubah"), icon: "frame", tone: "plain" };
    case "visual_asset.version.created":
    case "visual_asset.imported":
      return { text: translate("Versi aset dibuat"), icon: "frame", tone: "plain" };
    case "visual_asset.job.succeeded":
      return {
        text: translate("Job aset {kind} selesai", { kind: String(after.kind ?? "") }),
        icon: "check",
        tone: "good",
      };
    case "visual_asset.job.failed":
      return {
        text: translate("Job aset {kind} gagal", { kind: String(after.kind ?? "") }),
        icon: "warning",
        tone: "bad",
      };
    case "visual_asset.job.cancelled":
      return {
        text: translate("Job aset {kind} dibatalkan", { kind: String(after.kind ?? "") }),
        icon: "warning",
        tone: "warn",
      };
    case "visual_asset.preview.queued":
      return { text: translate("Pratinjau aset diantrekan"), icon: "frame", tone: "plain" };
    case "visual_asset.preview.succeeded":
      return { text: translate("Pratinjau aset siap"), icon: "frame", tone: "good" };
    case "visual_asset.batch.created":
      return { text: translate("Batch aset dibuat"), icon: "layers", tone: "plain" };
    case "studio.document.versioned":
      return { text: translate("Dokumen Studio tersimpan"), icon: "doc", tone: "plain" };
    case "studio.task.claimed":
      return { text: translate("Task Studio diambil penulis video"), icon: "gear", tone: "plain" };
    case "studio.task.succeeded":
      return { text: translate("Task Studio selesai"), icon: "check", tone: "good" };
    case "studio.task.failed":
      return { text: translate("Task Studio gagal"), icon: "warning", tone: "bad" };
    case "studio.task.cancelled":
      return { text: translate("Task Studio dibatalkan"), icon: "warning", tone: "warn" };
    case "studio.video.created":
      return { text: translate("Video Studio dibuat: {title}", { title: event.title ?? "" }), icon: "clapper", tone: "plain" };
    case "studio.submission.accepted":
      return { text: translate("Kiriman agen luar diterima"), icon: "inbox", tone: "good" };
    case "studio.credential_enrolled":
      return { text: translate("Token Studio dibuat"), icon: "key", tone: "plain" };
    case "studio.credential_revoked":
      return { text: translate("Token Studio dicabut"), icon: "key", tone: "plain" };
    case "studio.handed_off":
      return { text: translate("Video diserahkan ke produksi"), icon: "check", tone: "good" };
    case "artifact.promoted":
      return { text: translate("Artifact dipromosikan"), icon: "layers", tone: "plain" };
    case "artifact.registered":
      return { text: translate("Artifact terdaftar"), icon: "layers", tone: "plain" };
    case "artifact.handed_off":
      return { text: translate("Artifact diserahkan ke publikasi"), icon: "check", tone: "good" };
    case "protection.completed":
      return { text: translate("Logo dan perlindungan video terpasang"), icon: "shield", tone: "good" };
    case "workflow_instance.state":
      return { text: translate("Status job menjadi: {state}", { state: stateLabel(String(after.state)) }), icon: "layers", tone: "plain" };
    case "owner.preference.updated":
      return { text: translate("Preferensi pemilik diperbarui"), icon: "user", tone: "plain" };
    case "setting.changed":
      return { text: translate("Pengaturan berubah"), icon: "gear", tone: "plain" };
    case "destination.changed":
      return { text: translate("Destinasi berubah"), icon: "server", tone: "plain" };
    case "credential.set":
    case "credential.cleared":
      return { text: translate("Kredensial berubah"), icon: "key", tone: "plain" };
    default:
      // An action the feed has no sentence for yet still happened: show its code and reason
      // instead of dropping the event, which once left the panel claiming it was empty while the
      // log was full.
      return {
        text: `${event.action}${event.reason_code ? `: ${reasonLabel(event.reason_code)}` : ""}`,
        icon: "list",
        tone: "plain",
      };
  }
}


const EXEC_TEXT: Record<string, string> = {
  heartbeat_interval_seconds: "Interval heartbeat worker (detik)",
  lease_seconds: "Masa lease task yang berjalan (detik)",
  lease_grace_seconds: "Tenggang setelah lease habis (detik)",
  max_executions: "Eksekusi maksimum per task (yang pertama ditambah percobaan ulang)",
  backoff_base_seconds: "Jeda awal sebelum mengulang (detik)",
  backoff_factor: "Pengali jeda antar percobaan ulang",
  backoff_jitter: "Bagian acak yang ditambahkan ke jeda (0 sampai 1)",
  backoff_cap_seconds: "Jeda terlama sebelum mengulang (detik)",
  aging_per_minute: "Prioritas yang bertambah tiap menit menunggu",
  aging_cap: "Tambahan prioritas maksimum dari menunggu",
  worker_concurrency: "Jumlah task yang dikerjakan satu worker sekaligus",
  telemetry_stale_seconds: "Umur telemetri worker yang diabaikan (detik)",
  cancel_grace_seconds: "Waktu worker berhenti setelah dibatalkan (detik)",
  weight_headroom: "Bobot penjadwalan: kapasitas kosong",
  weight_load: "Bobot penjadwalan: beban saat ini",
  weight_locality: "Bobot penjadwalan: data sudah ada di node",
  weight_device: "Bobot penjadwalan: perangkat yang cocok",
  tick_interval_seconds: "Interval siklus penjadwal (detik)",
  dispatch_batch: "Jumlah task yang ditempatkan per siklus",
  hold_reminder_seconds: "Jeda pengingat untuk task yang tertahan (detik)",
};

const SETTING_TEXT: Record<string, [string, string]> = {
  "intake.workflow_key": [
    "Workflow yang dijalankan paket editorial yang diterima",
    "huruf kecil, angka, - dan _",
  ],
  "intake.render_workflow_key": [
    "Workflow untuk paket yang membawa render bundle (kosong: sama dengan di atas)",
    "huruf kecil, angka, - dan _",
  ],
  "visual.acquire.enabled": [
    "Jalankan job akuisisi ke router AI",
    "Aktif atau nonaktif; nonaktif memakai alur pabrik saja",
  ],
  "visual.acquire.router_base_url": [
    "Alamat router akuisisi (9Router), diakhiri /v1",
    "kuncinya adalah kredensial visual.acquire_router_api_key",
  ],
  "visual.import.max_items": ["Jumlah item per impor", "1 sampai 500"],
  "visual.import.max_file_mb": [
    "Ukuran berkas terbesar (MB)",
    "1 sampai 100. Worker render tidak menerima model di atas 100 MB",
  ],
  "visual.import.max_texture": ["Tekstur terbesar pada model 3D", "pilih nilai"],
  "visual.preview.seconds": ["Panjang pratinjau (detik)", "1 sampai 20"],
  "visual.preview.size": ["Bentuk pratinjau", "pilih nilai"],
  "visual.gate.min_memory_gb": ["Memori bebas minimum (GB)", "1 sampai 64. Kosong: seperempat memori mesin"],
  "visual.gate.min_disk_gb": ["Disk bebas minimum (GB)", "1 sampai 500"],
  "visual.model3d.judge_model": [
    "Model override untuk penulisan resep / visi warisan",
    "Dipakai untuk penulisan resep teks; juga memeriksa gambar hanya dalam mode visi warisan. Kosong memakai model Router Teks bersama.",
  ],
  "visual.model3d.wait_minutes": [
    "Waktu tunggu paket untuk model 3D (menit)",
    "Setelah itu video lanjut dengan gambar",
  ],
  "visual.model3d.generate": [
    "Buat model 3D bila perpustakaan dan katalog tidak punya",
    "Nonaktif membuat scene memakai gambarnya",
  ],
  "visual.model3d.generate_minutes": [
    "Tambahan waktu tunggu untuk model yang sedang dibuat (menit)",
    "5 sampai 120",
  ],
  "visual.model3d.shrink_minutes": [
    "Batas waktu menyusutkan model katalog yang terlalu besar (menit)",
    "5 sampai 1440 (satu hari)",
  ],
  "visual.model3d.max_source_triangles": [
    "Batas face model katalog sebelum dikecilkan",
    "50000 sampai 500000; model di atas 50000 dikecilkan ke sekitar 45000",
  ],
  "visual.model3d.max_render_triangles": [
    "Batas face model 3D saat render",
    "50000 sampai 500000; bawaan 50000",
  ],
  "visual.model3d.spin_rpm": [
    "Kecepatan putar model 3D",
    "Putaran kaku bila beat tidak menyebut rpm; 0,1 sampai 30; bawaan 5,6",
  ],
  "studio.skill.repair_attempts": [
    "Batas percobaan perbaikan skill dengan AI",
    "Pilih nol untuk memakai perbaikan otomatis tanpa AI saja",
  ],
  "studio.session.limit_minutes": [
    "Batas waktu sesi penulisan Studio (menit): develop, revisi, terjemahan",
    "Pilih jumlah menit yang tersedia",
  ],
  "studio.render.long_limit_minutes": [
    "Batas durasi video panjang (menit narasi)",
    "Berlaku untuk paket berikutnya. Batas waktu render ikut menyesuaikan",
  ],
  "studio.submission.max_kib": [
    "Ukuran terbesar satu kiriman agen luar (KiB)",
    "Kiriman yang lebih besar ditolak sebelum diperiksa",
  ],
  "exec.timeout.render": [
    "Batas waktu task kelas render (detik)",
    "untuk video sampai 10 menit; video lebih panjang mendapat waktu yang sebanding",
  ],
  "visual.acquire.router_model": [
    "Model yang diminta job akuisisi",
    "satu nama model yang terdaftar di router",
  ],
  "notify.critical": ["Gangguan kritis dan pemulihannya", "pilih nilai"],
  "notify.action": ["Keputusan yang perlu diambil", "pilih nilai"],
  "notify.failure": ["Tugas gagal atau tertahan", "pilih nilai"],
  "notify.publication": ["Hasil publikasi", "pilih nilai"],
  "notify.recovery": ["Pemulihan otomatis dalam ringkasan", "pilih nilai"],
  "notify.completion": ["Video selesai dalam ringkasan", "pilih nilai"],
  "notify.quiet": ["Aktifkan jam tenang", "pilih nilai"],
  "notify.daily": ["Kirim ringkasan harian", "pilih nilai"],
  "notify.weekly": ["Kirim ringkasan mingguan", "pilih nilai"],
  "notify.repeat": ["Ulangi pengingat selama tugas tertahan", "pilih nilai"],
  "notify.timezone": ["Zona waktu notifikasi", "pilih nilai"],
  "notify.quiet_start": ["Awal jam tenang", "jam dan menit"],
  "notify.quiet_hours": ["Lama jam tenang (jam)", "pilih nilai"],
  "notify.daily_at": ["Waktu ringkasan harian", "jam dan menit"],
  "notify.weekly_at": ["Waktu ringkasan mingguan", "jam dan menit"],
  "notify.weekday": ["Hari ringkasan mingguan", "pilih nilai"],
  "notify.telegram_chat_id": ["Chat Telegram penerima notifikasi", "angka, atau @nama"],
  "notify.dashboard_base_url": [
    "Alamat dashboard yang ditautkan di notifikasi",
    "alamat http atau https",
  ],
  "publish.youtube.privacy": [
    "Siapa yang bisa melihat video YouTube setelah diunggah",
    "private, unlisted, atau public",
  ],
  "publish.youtube.category_id": [
    "ID kategori YouTube untuk video yang diunggah",
    "angka, misalnya 27 (Education) atau 22 (People and Blogs)",
  ],
  "studio.image.base_url": [
    "Alamat router gambar",
    "alamat http atau https yang berakhiran /v1, bisa dijangkau runner dan server",
  ],
  "studio.image.model": ["Model gambar AI", "pilih dari daftar router"],
  "studio.image.fallback_base_url": [
    "Alamat penyedia gambar cadangan",
    "alamat http atau https berakhiran /v1, atau kosong bila tidak dipakai",
  ],
  "studio.image.fallback_model": [
    "Model gambar AI cadangan",
    "pilih dari daftar penyedia cadangan, atau kosong",
  ],
  "studio.image.price_usd": ["Harga satu gambar AI (USD)", "angka 0 sampai 100"],
  "studio.token.price_idr": ["Harga per 1 juta token AI (Rp)", "angka 0 sampai 10000000"],
  "studio.cost.daily_usd": ["Batas biaya AI per hari (USD)", "angka lebih dari 0"],
  "studio.cost.preset_daily_usd": ["Batas biaya AI per format per hari (USD)", "angka lebih dari 0"],
  "studio.cost.video_usd": ["Batas biaya AI per video (USD)", "angka lebih dari 0"],
  "studio.token.daily_million": ["Batas token AI per hari (juta)", "angka 0 atau lebih"],
  "studio.token.video_million": ["Batas token AI per video (juta)", "angka 0 atau lebih"],
  "studio.image.strategy": ["Sumber gambar adegan", "AI dulu atau stok dulu"],
  "studio.render.renderer": ["Renderer video", "Otomatis, HyperFrames, atau Remotion"],
  "studio.package.nearby_picture": ["Pinjam gambar terdekat", "Aktif atau nonaktif"],
  "studio.animation.2d_enabled": ["Animasi 2D", "Aktif atau nonaktif; reset memakai nilai server."],
  "studio.tts.engine": ["Mesin suara (TTS)", "Libra TTS"],
  "studio.tts.model": ["Model suara", "model milik mesin yang dipilih"],
  "studio.tts.voice": ["Suara Libra", "salah satu suara bawaan Libra"],
};

/** One line under a field: what it does and when it applies. Replaces the short "Isi: ..." hint. */
const SETTING_HELP: Record<string, string> = {
  "studio.image.base_url":
    "Alamat 9Router (kompatibel OpenAI), berakhiran /v1. Harus bisa dijangkau server dan runner. Berlaku untuk task gambar berikutnya.",
  "studio.image.model":
    "Pilih dari daftar model router: tekan Uji koneksi dulu untuk mengisinya. Berlaku untuk task gambar berikutnya.",
  "studio.image.fallback_base_url":
    "Penyedia kedua yang dipanggil runner hanya bila penyedia utama gagal: mesin lokal saat kuota awan habis, atau awan saat mesin lokal sibuk. Kosongkan untuk mematikan cadangan.",
  "studio.image.fallback_model":
    "Model milik penyedia cadangan; isi setelah Uji koneksi penyedia cadangan berhasil.",
  "studio.image.price_usd":
    "Harga satu gambar dalam dolar, angka 0 sampai 100. Hanya untuk catatan biaya; router tidak melaporkan harga.",
  "studio.token.price_idr":
    "Dipakai untuk memperkirakan biaya sesi AI yang penyedianya tidak melaporkan harga, seperti Relink. Contoh: paket 500 juta token seharga Rp115.000 berarti 230. Mengubahnya ikut mengubah perkiraan video lama; isi 0 untuk menyembunyikan perkiraan.",
  "studio.token.daily_million":
    "Dihitung dari token masuk dan keluar semua task AI hari ini (UTC). Tetap bekerja saat penyedia AI tidak melaporkan harga. Kosong atau 0 berarti tanpa batas.",
  "studio.token.video_million":
    "Menghentikan satu video yang memakai token jauh di atas biasanya. Video pendek umumnya di bawah 6 juta. Bila tercapai, task AI video itu menunggu sampai batas dinaikkan. Isi 0 untuk tanpa batas.",
  "studio.image.strategy":
    "Dari mana gambar adegan dicari lebih dulu. Dikirim ke runner untuk task gambar berikutnya.",
  "studio.render.renderer":
    "Otomatis memakai mesin yang terpasang dan mampu menggambar video itu. Mesin yang dipilih sendiri tidak diganti: bila tidak terpasang, render gagal dengan alasannya. Berlaku untuk paket yang dikirim berikutnya; video yang sudah dirender tidak berubah.",
  "studio.package.nearby_picture":
    "Adegan yang tidak mendapat gambar memakai gambar adegan terdekat, dan Anda diberi tahu saat meninjau. Foto dan adegan bukti tidak pernah meminjam. Bila nonaktif, video ditahan sampai gambarnya ada.",
  "studio.tts.engine":
    "Mesin yang membacakan narasi. Kosong: suara alur produksi. Libra adalah satu-satunya mesin yang didukung.",
  "studio.tts.model":
    "Tiap mesin punya satu model, terisi otomatis saat mesin dipilih. Berlaku untuk paket yang dikirim berikutnya; video yang sudah dirender tidak berubah.",
  "studio.tts.voice":
    "Wajib untuk Libra; tanpa suara, profil belum dipakai. Berlaku untuk paket yang dikirim berikutnya; video yang sudah dirender tidak berubah.",
};

export const settingHelp = (key: string): string | undefined => {
  const help = SETTING_HELP[key];
  return help === undefined ? undefined : translate(help);
};

/** The names of the fixed choices of production settings; a value with no entry is shown as it is. */
const CHOICE_LABELS: Record<string, Record<string, string>> = {
  "visual.import.max_texture": {
    1024: "1024 piksel",
    2048: "2048 piksel",
    4096: "4096 piksel (paling besar)",
  },
  "visual.preview.size": {
    "1080x1920": "Tegak (1080×1920)",
    "1920x1080": "Mendatar (1920×1080)",
  },
  "studio.tts.engine": {
    libra: "Libra",
  },
  "notify.weekday": {"Monday": "Senin", "Tuesday": "Selasa", "Wednesday": "Rabu", "Thursday": "Kamis", "Friday": "Jumat", "Saturday": "Sabtu", "Sunday": "Minggu"},
  "studio.animation.2d_enabled": { true: "Aktif", false: "Nonaktif" },
  "studio.package.nearby_picture": { true: "Aktif", false: "Nonaktif" },
  "studio.render.renderer": {
    auto: "Otomatis (yang tersedia dan mampu)",
    hyperframes: "HyperFrames",
    remotion: "Remotion (untuk klip dan ukuran selain 1080x1920)",
  },
  "studio.image.strategy": {
    ai_first: "AI dulu (gambar buatan AI)",
    stock_first: "Stok dulu (foto dan video stok)",
  },
};

export const choiceLabel = (key: string, value: string): string =>
  translate(CHOICE_LABELS[key]?.[value] ?? (key.startsWith("notify.") && value === "true" ? "Aktif" : key.startsWith("notify.") && value === "false" ? "Nonaktif" : value));

/** The words for a setting in the dashboard's language; the API's own text when there are none. */
export function settingText(key: string, description: string, hint: string): [string, string] {
  const known = SETTING_TEXT[key];
  if (known) return [translate(known[0]), translate(known[1])];
  if (key.startsWith("exec.timeout.")) {
    return [
      translate("Batas waktu task kelas {class} (detik)", {
        class: key.slice("exec.timeout.".length),
      }),
      translate("detik bulat, lebih dari 0"),
    ];
  }
  const exec = EXEC_TEXT[key.replace(/^exec\./, "")];
  return exec && key.startsWith("exec.")
    ? [translate(exec), translate("angka")]
    : [description, hint];
}

const CREDENTIAL_TEXT: Record<string, string> = {
  "notify.telegram_bot_token": "Token bot Telegram (notifikasi)",
  "notify.webhook_url": "URL webhook notifikasi",
  "backup.restic_password": "Password repository restic (backup)",
  "youtube.client_id": "Client ID OAuth Google (YouTube)",
  "youtube.client_secret": "Client secret OAuth Google (YouTube)",
  "meta.app_id": "App ID aplikasi Meta (Instagram)",
  "meta.app_secret": "App Secret aplikasi Meta (Instagram)",
  "meta.login_config_id": "Configuration ID login Facebook (Instagram)",
};

export const credentialText = (name: string, fallback: string) =>
  translate(CREDENTIAL_TEXT[name] ?? fallback);

// --- Inventaris ---------------------------------------------------------------------------

export const EDITORIAL: Record<string, [string, Tone]> = {
  draft: ["Draf", "plain"],
  in_research: ["Riset", "busy"],
  in_review: ["Direview", "warn"],
  revision_required: ["Perlu revisi", "warn"],
  approved: ["Disetujui", "good"],
  approved_for_handoff: ["Naskah selesai", "good"],
  on_hold: ["Ditunda", "warn"],
  rejected: ["Ditolak", "bad"],
  superseded: ["Digantikan", "plain"],
};

// The stage of the editorial pipeline an item belongs to.
const ARTIFACTS: Record<string, string> = {
  topic: "Topic",
  research: "Riset",
  concept: "Konsep",
  treatment: "Alur cerita",
  deliverable: "Brief",
  handoff: "Handoff",
};

export const ARTIFACT_TYPES = Object.keys(ARTIFACTS);
export const artifactLabel = (type: string) => translate(ARTIFACTS[type] ?? type);

// Where an item stands, from the engine's facts first and then the editorial status.
const POSISI: Record<string, [string, Tone]> = {
  terbit: ["Terbit", "good"],
  di_engine: ["Di engine", "busy"],
  siap_ke_engine: ["Siap ke engine", "good"],
  belum_direview: ["Belum direview", "warn"],
  ditunda: ["Ditunda", "warn"],
  disetujui: ["Disetujui", "good"],
  baru_dimulai: ["Baru dimulai", "plain"],
  hanya_di_git: ["Hanya di Git", "plain"],
  belum_dilaporkan: ["Belum dilaporkan", "plain"],
};

export const POSISI_KEYS = Object.keys(POSISI);
export const posisiLabel = (value: string) => translate(POSISI[value]?.[0] ?? value);
export const posisiTone = (value: string): Tone => POSISI[value]?.[1] ?? "plain";

export const EDITORIAL_STATUSES = Object.keys(EDITORIAL);
export const editorialLabel = (status: string) => translate(EDITORIAL[status]?.[0] ?? status);
export const editorialTone = (status: string): Tone => EDITORIAL[status]?.[1] ?? "plain";

const ENGINE: Record<string, [string, Tone]> = {
  accepted: ["Diterima", "plain"],
  in_progress: ["Diproduksi", "busy"],
  awaiting_approval: ["Menunggu persetujuan", "warn"],
  hold: ["Ditahan", "warn"],
  done: ["Selesai", "good"],
  failed: ["Gagal", "bad"],
  cancelled: ["Dibatalkan", "plain"],
};

export const ENGINE_STATUSES = Object.keys(ENGINE);
export const engineLabel = (status: string) => translate(ENGINE[status]?.[0] ?? status);
export const engineTone = (status: string): Tone => ENGINE[status]?.[1] ?? "plain";

const SOURCES: Record<string, string> = {
  video_editorial: "Video Editorial",
  git_repository: "Git Repository",
  engine: "Engine",
};

export const SOURCE_KEYS = Object.keys(SOURCES);
export const sourceLabel = (source: string) => translate(SOURCES[source] ?? source);

const EVENT_KINDS: Record<string, string> = {
  "editorial.status_changed": "Status editorial berubah",
  "repository.scanned": "Repositori dipindai",
  "intake.accepted": "Paket diterima intake",
  "workflow.finished": "Job selesai",
  "render.attempt_started": "Render dimulai",
  "render.attempt_finished": "Render berakhir",
  "qc.completed": "QC selesai",
  "approval.decided": "Keputusan persetujuan",
  "publication.handoff": "Diserahkan ke publikasi",
  "publication.published": "Terbit",
  "publication.retry_wait": "Unggah menunggu ulang",
  "publication.failed": "Unggah gagal",
};

/** Unknown kinds keep their code, so a producer's new kind is visible before it has a label. */
export const eventKindLabel = (kind: string) => translate(EVENT_KINDS[kind] ?? kind);
