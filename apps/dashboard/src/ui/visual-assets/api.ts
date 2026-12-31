import { readLocale } from "../preferences";
import { useCallback } from "react";
import { api, ApiError, csrf, unwrap, type Schemas } from "../../api/client";
import { useResource, type Resource } from "../hooks";
import { translate } from "../i18n";

export type Asset = Schemas["AssetSummary"];
export type ScienceTemplate = Schemas["ScienceTemplate"];
export type AssetPage = Schemas["AssetPage"];
export type AssetDetail = Schemas["AssetDetail"];
export type Version = Schemas["VisualVersion"];
export type VersionDetail = Schemas["VisualVersionDetail"];
export type VersionReview = Schemas["VersionReview"];
export type Validation = Schemas["VisualValidation"];
export type Batch = Schemas["BatchView"];
export type BatchItem = Schemas["BatchItemView"];
export type Job = Schemas["JobView"];
export type JobEvent = Schemas["JobEvent"];
export type Preview = Schemas["PreviewView"];
export type Schedule = Schemas["ScheduleView"];
export type Status = Schemas["WorkStatus"];
export type Preflight = Schemas["PreflightResult"];
export type ImportManifest = Schemas["ImportManifest"];
export type ImportItem = Schemas["ImportItem"];
export type Demand = Schemas["DemandSummary"];
export type DemandPage = Schemas["DemandPage"];
export type DemandDetail = Schemas["DemandDetail"];
export type DemandCandidate = Schemas["DemandCandidate"];
export type CompatibleVersion = Schemas["CompatibleVersion"];
export type VideoVisuals = Schemas["VideoVisuals"];
export type Acquisition = Schemas["AcquireView"];
export type AcquisitionOptions = Schemas["AcquireOptions"];
export type AcquisitionPage = Schemas["AcquirePage"];
export type Humanoids = Schemas["Humanoids"];
export type HumanoidCharacter = Schemas["HumanoidCharacter"];
export type HumanoidModel = Schemas["HumanoidModel"];
export type AcquisitionEvent = Schemas["AcquireEvent"];

const ROOT = "/v1/owner/visual-assets";
const WORK = `${ROOT}/work`;

/**
 * Read once when the page opens, and again only when the page asks. The visual pages never poll:
 * the edge limits the owner route to 30 requests a minute, and a page of polled resources would
 * spend that budget while nobody is looking.
 */
export function useOnce<T>(load: () => Promise<T>): Resource<T> {
  return useResource(load, false);
}

/** The bytes of one object: the API route, under the prefix the ingress keeps for it. */
const OBJECTS = `/api${ROOT}/objects`;

/**
 * The queue, the resource gate, and the limits one request reads. It is read again when the owner
 * opens another section, so a count never shows a decision that was already taken.
 */
export function useStatus(section: string): Resource<Status> {
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a new section is a new read
  return useOnce(useCallback(() => unwrap(api.GET(`${WORK}/status`)), [section]));
}

/** What each work kind does, in the words the queue shows. */
export const KIND_LABEL: Record<string, string> = {
  import: "Impor",
  preview: "Pratinjau",
  validate: "Validasi",
  acquire: "Akuisisi",
  generate: "Buat model 3D",
};

export const KIND_EFFECT: Record<string, string> = {
  import: "Membaca berkas yang sudah diunggah dan mendaftarkannya sebagai aset.",
  preview: "Merender cuplikan pendek memakai worker render yang sama dengan produksi.",
  validate: "Memeriksa ulang berkas teknis: sha256, ukuran, dan batas format.",
  acquire: "Mencari sumber, memeriksa lisensinya, dan mendaftarkan kandidat aset.",
  generate: "Menulis resep Sculta, membangun model 3D, memeriksanya, lalu mendaftarkannya.",
};

export const kindLabel = (kind: string): string => translate(KIND_LABEL[kind] ?? kind);
export const kindEffect = (kind: string): string => (KIND_EFFECT[kind] ? translate(KIND_EFFECT[kind]) : "");

export const VERSION_STATUS_LABEL: Record<string, string> = {
  draft: "Draf",
  approved: "Disetujui",
  quarantined: "Karantina",
  deprecated: "Usang",
};

export const versionStatusLabel = (status: string): string => translate(VERSION_STATUS_LABEL[status] ?? status);

export const BATCH_STATE_LABEL: Record<string, string> = {
  queued: "Menunggu",
  running: "Berjalan",
  succeeded: "Selesai",
  failed: "Gagal",
  partial: "Sebagian",
  cancelled: "Dibatalkan",
};

export const batchStateLabel = (state: string): string => translate(BATCH_STATE_LABEL[state] ?? state);

export const JOB_STATUS_LABEL: Record<string, string> = {
  queued: "Menunggu",
  retry_wait: "Dicoba ulang otomatis",
  running: "Berjalan",
  paused: "Dijeda",
  needs_action: "Perlu tindakan",
  succeeded: "Selesai",
  failed: "Gagal",
  cancelled: "Dibatalkan",
};

export const jobStatusLabel = (status: string): string => translate(JOB_STATUS_LABEL[status] ?? status);

export function jobTone(status: string): string {
  if (status === "succeeded") return "good";
  if (status === "failed") return "bad";
  if (status === "needs_action") return "warn";
  if (status === "running" || status === "queued" || status === "retry_wait") return "busy";
  return "plain";
}

export function versionTone(status: string | null | undefined): string {
  if (status === "approved") return "good";
  if (status === "quarantined") return "bad";
  if (status === "deprecated") return "plain";
  return "warn";
}

export const DEMAND_STATE_LABEL: Record<string, string> = {
  open: "Terbuka",
  paused: "Dijeda",
  satisfied: "Terpenuhi",
  cancelled: "Dibatalkan",
};

export const demandStateLabel = (state: string): string => translate(DEMAND_STATE_LABEL[state] ?? state);

export function demandTone(state: string): string {
  if (state === "satisfied") return "good";
  if (state === "open") return "warn";
  return "plain";
}

/** What a requirement is doing, in the words the Video pages show. */
export const RESOLUTION_LABEL: Record<string, string> = {
  made: "Digambar di scene",
  reusable: "Memakai model katalog",
  satisfied: "Permintaan terpenuhi",
  demand: "Menunggu aset",
  capability_gap: "Belum dibuat",
  optional_missing: "Belum dibuat (opsional)",
  cancelled: "Dibatalkan",
};

export const resolutionLabel = (resolution: string): string =>
  translate(RESOLUTION_LABEL[resolution] ?? resolution);

export function resolutionTone(resolution: string): string {
  if (["made", "reusable", "satisfied"].includes(resolution)) return "good";
  if (resolution === "demand" || resolution === "capability_gap") return "warn";
  return "plain";
}

const REASON_LABEL: Record<string, string> = {
  "drawn as an object of its scenes": "Objeknya digambar langsung di scene ini",
  "its scenes have their own drawing or picture": "Scene ini punya gambar sendiri",
  "exact approved version": "Model katalog yang persis cocok",
  "compatible approved version": "Model katalog yang cocok",
  "no compatible approved asset": "Belum ada di scene, dan katalog tidak punya model yang cocok",
  "optional and nothing compatible": "Naskah menandainya opsional, dan katalog tidak punya model yang cocok",
  no_compatible_asset: "Menunggu pencarian di katalog gratis",
  catalog_search_failed: "Pencarian di katalog gratis gagal",
  no_catalog_model: "Tidak ada model yang cocok di katalog gratis",
  catalog_model_importing: "Model dari katalog gratis sedang diimpor",
  model_checking: "Model sedang diperiksa dari beberapa sudut",
  model_optimizing: "Model katalog sedang disusutkan; video tidak menunggunya",
  "visual.model_optimizing": "Menunggu giliran penyusutan model",
  not_a_single_object: "Bukan satu benda utuh, jadi scene memakai gambar",
  candidate_waits_for_review: "Model ditemukan, tinjau kandidatnya",
  model_generating: "Model 3D sedang dibuat",
  model_generation_failed: "Tiga percobaan membuat model ditolak; scene memakai gambar",
  generation_router_unconfigured: "Router teks belum bisa dipakai; periksa alamat, model, dan kuncinya di Pengaturan",
  generation_engine_unavailable: "Sculta tidak terpasang di server API",
  generation_rights_unreviewed: "Berhenti di pemeriksaan lama yang sudah dihapus; tekan Cari atau buat lagi",
  needs_documentary_source: "Scene dokumenter butuh sumber asli, jadi model buatan tidak dipakai",
  movement_not_possible: "Gerakan tanaman, batu, atau bentang alam belum bisa dibuat; scene memakai gambar",
  "models.size_unsupported": "Ukuran atau fps video ini tidak mendukung 3D",
  "models.share_reached": "Video sudah mencapai batas durasi 3D",
  "models.limit": "Video sudah memakai jumlah model terbanyak",
  "models.unreadable": "Berkas model tidak bisa dibaca",
  "models.does_not_fit": "Model tidak muat di bingkai",
  "motion.not_made": "Bagian yang bergerak tidak berhasil dibuat; scene memakai gambar diam",
  "motion.choreography_invalid": "Rencana gerak tidak cocok dengan narasi scene ini",
  "motion.picture_has_no_parts": "Foto atau gambar AI tidak punya bagian yang bisa digerakkan",
  "motion.size_unsupported": "Ukuran atau fps video ini tidak mendukung gambar bergerak",
  "motion.limit": "Video sudah memakai jumlah lapisan gambar terbanyak",
  "motion.unreadable": "Berkas gambar bergerak tidak bisa dipakai",
};

/** Why a need or a demand stands where it is, in words when the server sent a known reason. */
export const reasonText = (reason: string | null | undefined): string =>
  reason ? translate(REASON_LABEL[reason] ?? reason) : "—";

/** Why a version cannot serve a demand, said as a sentence rather than a code. */
export function incompatibilityText(reason: string | null): string {
  if (!reason) return translate("Cocok");
  if (reason === "category") return translate("Kategori berbeda");
  if (reason === "factuality") return translate("Gaya tidak dokumenter");
  if (reason === "licence") return translate("Lisensi tidak mengizinkan pemakaian ini");
  if (reason === "validation_failed") return translate("Validasi teknis gagal");
  const [kind, value] = reason.split(":", 2);
  if (kind === "features") return translate("Fitur belum ada: {value}", { value });
  if (kind === "actions") return translate("Aksi belum didukung: {value}", { value });
  if (kind === "projection") return translate("Proyeksi {value}, bukan yang diminta", { value });
  if (kind === "format") return translate("Format {value} tidak dipakai", { value: value.toUpperCase() });
  if (kind === "style") return translate("Gaya {value}, bukan yang diminta", { value });
  return reason;
}


export const CHARACTER_LABEL: Record<string, string> = {
  man: "Pria",
  woman: "Wanita",
  boy: "Anak laki-laki",
  girl: "Anak perempuan",
};

const HUMANOID_REASON: Record<string, string> = {
  procedural: "Figur sederhana dipilih di Visual Asset Studio.",
  not_human: "Warna kulitnya bukan warna manusia, jadi figur sederhana yang dipakai.",
  no_model: "Belum ada model yang bisa dipakai untuk karakter ini.",
  model_unreadable: "Berkas modelnya tidak terbaca saat paket disusun. Susun paket ulang.",
  too_many_models: "Video ini sudah memakai 12 model, batas satu paket.",
  no_render_worker: "Tidak ada worker render yang aktif. Figur sederhana dipakai sampai worker berjalan.",
  render_worker_outdated: "Worker render yang aktif belum bisa menggambar karakter ber-rangka. Perbarui worker itu.",
  "visual.humanoid_missing": "Versi ini tidak ada atau berkasnya tidak tersedia. Pilih model lain.",
  "visual.humanoid_incompatible": "Rangka atau gerakannya tidak cocok. Lihat validasi teknis versi ini.",
  "visual.humanoid_not_approved": "Versi ini belum disetujui. Setujui di halaman asetnya.",
  "visual.humanoid_licence": "Sumber atau lisensinya belum diverifikasi. Verifikasi di halaman asetnya.",
};

/** Why a character is not drawn by the first choice, as a sentence with the way out. */
export function humanoidReason(reason: string): string {
  if (reason.startsWith("missing_clips:"))
    return translate("Modelnya tidak punya gerakan: {value}.", {
      value: reason.slice("missing_clips:".length).split(",").join(", "),
    });
  return HUMANOID_REASON[reason] ? translate(HUMANOID_REASON[reason]) : reason;
}

/** The bytes of one version, served by the registry with the owner's cookie. */
export const versionContentUrl = (versionId: string) =>
  `/api/v1/owner/visual-assets/versions/${encodeURIComponent(versionId)}/content`;

/** One of the three files a finished preview produced. */
export const previewContentUrl = (jobId: string, kind: "video" | "poster" | "contact") =>
  `/api/v1/owner/visual-assets/work/previews/${encodeURIComponent(jobId)}/content/${kind}`;

/** A registered artifact, as other pages already show one. */
export const artifactUrl = (artifactId: string) =>
  `/api/v1/owner/artifacts/${encodeURIComponent(artifactId)}/content`;

/** A format as the owner reads it: the extension, never the MIME type. */
export const formatLabel = (format: string | null | undefined) => (format ?? "?").toUpperCase();

/** The SHA-256 of a file, computed in the browser so the upload names its own bytes. */
export async function sha256Of(file: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

type Uploaded = { artifact_id: string; sha256: string; bytes: number; created: boolean };

/** Upload the bytes under their own hash; the same content twice returns the same artifact. */
export async function uploadObject(file: Blob, sha256: string, contentType: string): Promise<Uploaded> {
  const response = await fetch(
    `${OBJECTS}/${sha256}?content_type=${encodeURIComponent(contentType)}`,
    {
      method: "PUT",
      credentials: "same-origin",
      body: file,
      headers: { "X-CSRF-Token": csrf(), "Content-Type": contentType },
    },
  );
  const body = await response.json().catch(() => undefined);
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event("ve:signed-out"));
    const error = (body as { error?: { code?: string; message?: string } } | undefined)?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "http.error",
      error?.message ?? `The API answered ${response.status}`,
    );
  }
  return body as Uploaded;
}

/** The content type sent with an upload, chosen by the file's own extension. */
export function contentTypeOf(name: string, format: string): string {
  const extension = (name.split(".").pop() ?? format).toLowerCase();
  const types: Record<string, string> = {
    png: "image/png",
    webp: "image/webp",
    jpg: "image/jpeg",
    jpeg: "image/jpeg",
    svg: "image/svg+xml",
    glb: "model/gltf-binary",
    gltf: "model/gltf+json",
    usdz: "model/vnd.usdz+zip",
  };
  return types[extension] ?? "application/octet-stream";
}

/** The kind of preview a registered version can actually produce. */
export function previewKind(format: string | null | undefined): "2d" | "3d" | "none" {
  const value = (format ?? "").toLowerCase();
  if (["glb", "gltf", "usdz", "obj"].includes(value)) return "3d";
  if (["png", "webp", "jpg", "jpeg", "svg"].includes(value)) return "2d";
  return "none";
}

export function gateText(gate: Status["gate"]): [string, string] {
  const ok = Boolean(gate.ok);
  const code = typeof gate.code === "string" ? gate.code : undefined;
  if (ok) return [translate("Pekerjaan berat boleh berjalan"), "good"];
  if (code === "resource.unknown")
    return [translate("Status resource belum diketahui; pekerjaan ditunda"), "warn"];
  if (code === "resource.production_busy")
    return [translate("Produksi sedang berjalan; pekerjaan ditunda"), "warn"];
  if (code === "resource.memory_low") {
    const gib = (key: string) => (Number((gate.detail as Record<string, unknown>)?.[key] ?? 0) / 1024 ** 3).toFixed(1);
    return [
      translate(
        "Memori komputer sedang penuh: tersedia {free} GiB, perlu {need} GiB. Pekerjaan berjalan lagi sendiri setelah memori longgar",
        { free: gib("mem_available_bytes"), need: gib("mem_required_bytes") },
      ),
      "warn",
    ];
  }
  if (code === "resource.disk_low")
    return [translate("Ruang disk hampir habis; pekerjaan ditunda sampai ada ruang kosong"), "warn"];
  return [code ? translate("Ditahan: {code}", { code }) : translate("Ditahan"), "bad"];
}

/** What the server's subject, kind and accuracy words are called on screen. */
export const SCIENCE_LABEL: Record<string, string> = {
  geology: "Geologi",
  geography: "Geografi",
  astronomy: "Astronomi",
  physics: "Fisika",
  chemistry: "Kimia",
  biology: "Biologi",
  photo: "Foto",
  ai_image: "Ilustrasi AI",
  imagery: "Citra satelit atau teleskop",
  map: "Peta",
  diagram: "Diagram",
  globe: "Bola planet",
  terrain: "Medan nyata",
  model: "Model objek",
  molecule: "Molekul dan kristal",
  measured: "Dari pengukuran atau pengamatan",
  computed: "Dihitung dari data",
  schematic: "Skema, tidak berskala",
};

/** A word the dashboard does not know is shown as the server wrote it. */
export const scienceLabel = (word: string) =>
  SCIENCE_LABEL[word] ? translate(SCIENCE_LABEL[word]) : word.replaceAll("_", " ");

export const dimensionLabel = (dimension: string) =>
  dimension.toUpperCase().replace(".", readLocale() === "en" ? "." : ",");

/** The half of a bilingual text the reader's language asks for. */
export const inLocale = (value: { id: string; en: string }) =>
  readLocale() === "en" ? value.en : value.id;
