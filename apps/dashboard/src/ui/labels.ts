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
  UNCERTAIN: ["Belum pasti", "warn"],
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
  "publish.upload_interrupted": "Upload terputus; periksa kanal dan catat hasilnya sebelum mengulang",
  "publish.artifact_unreadable": "Berkas video tidak bisa dibaca",
  "publish.schedule_passed": "Waktu tayang yang dipilih sudah lewat; ulangi dengan waktu baru",
  "publish.scope_insufficient":
    "Izin YouTube belum cukup untuk mengubah metadata; sambungkan ulang tujuan di Pengaturan > Publikasi",
  "publish.video_not_found": "Video tidak ditemukan di kanal; mungkin sudah dihapus",
  "publish.thumbnail_not_ready": "Video belum selesai diproses, thumbnail belum bisa dipasang",
  "publish.thumbnail_forbidden":
    "Platform melarang pemasangan thumbnail untuk kanal ini; periksa verifikasi kanal",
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
    "Alamat router gambar (9Router, kompatibel OpenAI)",
    "alamat http atau https yang berakhiran /v1, bisa dijangkau runner dan server",
  ],
  "studio.image.model": ["Model gambar AI", "nama model dari router; uji koneksi untuk memilih dari daftar"],
  "studio.image.price_usd": ["Harga satu gambar AI (USD)", "angka 0 sampai 100; dicatat di biaya AI"],
  "studio.image.strategy": [
    "Sumber gambar adegan yang dicoba lebih dulu",
    "ai_first (gambar AI dulu) atau stock_first (footage stok dulu)",
  ],
  "studio.render.renderer": [
    "Renderer video Studio",
    "hyperframes atau remotion; bundel berklip atau selain 1080x1920 tetap memakai remotion",
  ],
  "studio.tts.engine": [
    "Mesin suara (TTS) video Studio",
    "f5, libra, atau piper; kosong: suara alur produksi",
  ],
  "studio.tts.model": ["Model suara", "nama model mesin itu, misalnya F5-TTS-INDO-FINETUNE-V2"],
  "studio.tts.voice": ["Suara Libra", "nama suara Libra; hanya untuk libra"],
  "studio.tts.nfe": ["Langkah difusi (nfe)", "angka bulat 8 sampai 64; hanya untuk f5 dan piper"],
};

/** The words for a setting in the dashboard's language; the API's own text when there are none. */
export function settingText(key: string, description: string, hint: string): [string, string] {
  const known = SETTING_TEXT[key];
  if (known) return known;
  if (key.startsWith("exec.timeout.")) {
    return [`Batas waktu task kelas ${key.slice("exec.timeout.".length)} (detik)`, "detik bulat, lebih dari 0"];
  }
  const exec = EXEC_TEXT[key.replace(/^exec\./, "")];
  return exec && key.startsWith("exec.") ? [exec, "angka"] : [description, hint];
}

const CREDENTIAL_TEXT: Record<string, string> = {
  "notify.telegram_bot_token": "Token bot Telegram (notifikasi HOLD)",
  "notify.webhook_url": "URL webhook notifikasi",
  "backup.restic_password": "Password repository restic (backup)",
  "youtube.client_id": "Client ID OAuth Google (YouTube)",
  "youtube.client_secret": "Client secret OAuth Google (YouTube)",
  "studio.image_api_key": "Kunci API router gambar (gambar AI Studio)",
};

export const credentialText = (name: string, fallback: string) => CREDENTIAL_TEXT[name] ?? fallback;

// --- Inventaris ---------------------------------------------------------------------------

const EDITORIAL: Record<string, [string, Tone]> = {
  draft: ["Draf", "plain"],
  in_research: ["Riset", "busy"],
  in_review: ["Direview", "warn"],
  revision_required: ["Perlu revisi", "warn"],
  approved: ["Disetujui", "good"],
  approved_for_handoff: ["Siap handoff", "good"],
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
export const artifactLabel = (type: string) => ARTIFACTS[type] ?? type;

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
export const posisiLabel = (value: string) => POSISI[value]?.[0] ?? value;
export const posisiTone = (value: string): Tone => POSISI[value]?.[1] ?? "plain";

export const EDITORIAL_STATUSES = Object.keys(EDITORIAL);
export const editorialLabel = (status: string) => EDITORIAL[status]?.[0] ?? status;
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
export const engineLabel = (status: string) => ENGINE[status]?.[0] ?? status;
export const engineTone = (status: string): Tone => ENGINE[status]?.[1] ?? "plain";

const SOURCES: Record<string, string> = {
  video_editorial: "Video Editorial",
  git_repository: "Git Repository",
  engine: "Engine",
};

export const SOURCE_KEYS = Object.keys(SOURCES);
export const sourceLabel = (source: string) => SOURCES[source] ?? source;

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
export const eventKindLabel = (kind: string) => EVENT_KINDS[kind] ?? kind;
