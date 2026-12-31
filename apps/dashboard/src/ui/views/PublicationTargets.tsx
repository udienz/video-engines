/** What one approval of an output does: its protection, and the targets the handoff planned. */
import { api, unwrap, type Schemas } from "../../api/client";
import { translate } from "../i18n";
import { ReasonAction } from "../parts";

type Plan = Schemas["PublicationPlan"];
type Protection = Schemas["ProtectionStatus"];

export const PLATFORMS: Record<string, string> = {
  youtube: "YouTube",
  instagram: "Instagram Reels",
  tiktok: "TikTok",
};

/** Who can watch a YouTube upload, in the owner's words. */
const PRIVACY: Record<string, () => [string, string]> = {
  public: () => [translate("Publik"), translate("Publik: semua orang bisa menonton")],
  unlisted: () => [translate("Tidak terdaftar"), translate("Tidak terdaftar: hanya yang punya tautan")],
  private: () => [translate("Privat"), translate("Privat: hanya Anda")],
};

export function youtubeAudience(privacy: string | null | undefined, scheduled: boolean): string {
  if (scheduled) return translate("Privat sampai jadwal tayang, lalu publik");
  return PRIVACY[privacy ?? ""]?.()[1] ?? translate("privasi sesuai pengaturan YouTube");
}

const STATES: Record<Schemas["Target"]["state"], () => [string, string]> = {
  ready: () => [translate("Akan diunggah"), "good"],
  done: () => [translate("Sudah diserahkan"), "plain"],
  not_ready: () => [translate("Tujuan belum siap"), "warn"],
  missing: () => [translate("Belum ada tujuan"), "warn"],
  unsupported: () => [translate("Belum bisa diunggah otomatis"), "plain"],
};

/** The read-only target plan, in place of picking a destination by hand. */
export function TargetSummary({ plan }: { plan: Plan }) {
  const blocked = plan.targets.some((t) => t.state === "not_ready" || t.state === "missing");
  return (
    <div className="grid gap-2">
      <p className="m-0 font-bold">
        {translate("Rencana publikasi brand {brand}", { brand: plan.brand_id ?? "" })}
      </p>
      <ul className="m-0 grid list-none gap-1.5 p-0">
        {plan.targets.map((target) => {
          const [label, tone] = STATES[target.state]();
          const view = target.destination_id
            ? plan.target_plans?.[target.destination_id]
            : undefined;
          const issues = (view?.issues ?? []) as {
            code?: string;
            message?: string;
            action?: string;
            warning?: boolean;
          }[];
          const needsAccount =
            target.platform === "tiktok" &&
            issues.some((issue) =>
              [
                "tiktok.permission_missing",
                "tiktok.account_not_connected",
                "tiktok.media_origin_missing",
              ].includes(issue.code ?? ""),
            );
          return (
            <li key={target.platform} className="grid gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <strong>{PLATFORMS[target.platform] ?? target.platform}</strong>
                {target.label && <span>{target.label}</span>}
                <span className={`badge ${tone}`}>{label}</span>
                {view?.account_id && (
                  <span className="muted text-sm">
                    {translate("Akun {account}", { account: view.account_id })}
                  </span>
                )}
                {target.state === "ready" && target.privacy && (
                  <span className="text-sm">{PRIVACY[target.privacy]?.()[0] ?? target.privacy}</span>
                )}
                {view?.mode === "public" && (
                  <span className="text-sm">{translate("Publik")}</span>
                )}
              </div>
              {issues
                .filter((issue) => !issue.warning)
                .map((issue, index) => (
                  <small key={`${issue.code ?? "issue"}-${index}`} className="failure block">
                    {issue.message ?? issue.code}
                    {issue.action ? ` — ${issue.action}` : ""}
                  </small>
                ))}
              {needsAccount && (
                <small className="block">
                  <a href="#/pengaturan/publikasi">
                    {translate("Perbaiki akun atau izin TikTok di Pengaturan → Publikasi")}
                  </a>
                </small>
              )}
            </li>
          );
        })}
      </ul>
      {blocked && (
        <p className="m-0">
          <a href="#/pengaturan/publikasi">{translate("Siapkan tujuan di Pengaturan")}</a>
        </p>
      )}
      {plan.missing_channels.length > 0 && (
        <p className="failure m-0" role="alert">
          {translate("Alamat kanal resmi belum diisi, jadi belum bisa diserahkan.")}{" "}
          <a href="#/pengaturan/publikasi">{translate("Isi di Footer deskripsi")}</a>
        </p>
      )}
      {plan.targets.map(
        (target) =>
          target.caption != null && (
            <details key={target.platform}>
              <summary>
                {translate("Caption {platform}", { platform: PLATFORMS[target.platform] ?? target.platform })}
              </summary>
              <pre className="m-0 mt-2 rounded-md border bg-muted p-3 text-sm break-words whitespace-pre-wrap">
                {target.caption || translate("Tanpa deskripsi.")}
              </pre>
              <p className="muted m-0 mt-1 text-sm">
                {translate("Sesuai default tujuan. Perubahan di bawah ikut dikirim.")}
              </p>
            </details>
          ),
      )}
      <details>
        <summary>{translate("Deskripsi yang dikirim")}</summary>
        <pre className="m-0 mt-2 rounded-md border bg-muted p-3 text-sm break-words whitespace-pre-wrap">
          {plan.description || translate("Tanpa deskripsi.")}
        </pre>
        <p className="muted m-0 mt-1 text-sm">
          {translate("Bab, tagar, dan kredit footage ditambahkan saat unggah bila ada.")}
        </p>
      </details>
    </div>
  );
}

/** Where the logo step stands, with the one action that moves it on. */
export function ProtectionNotice({
  protection,
  jobId,
  published,
  done,
}: {
  protection: Protection;
  jobId: string;
  published: boolean;
  done: () => void;
}) {
  const again = (
    <ReasonAction
      label={translate("Proteksi ulang")}
      subject={protection.source_artifact_id.slice(0, 8)}
      required={false}
      run={() =>
        unwrap(
          api.POST("/v1/owner/protection/sources/{artifact_id}", {
            params: { path: { artifact_id: protection.source_artifact_id } },
          }),
        )
      }
      done={done}
    />
  );
  if (protection.state === "protected") {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <span className="badge good">
          {translate("Berlogo versi {version}", { version: protection.logo_version ?? 0 })}
        </span>
        {!published && again}
      </div>
    );
  }
  if (protection.state === "waiting_logo") {
    return (
      <p className="failure" role="status">
        {translate("Menunggu logo bersama. Video ini belum bisa disetujui.")}{" "}
        <a href="#/pengaturan/proteksi">{translate("Unggah logo")}</a>
      </p>
    );
  }
  if (protection.state === "failed") {
    return (
      <div className="failure" role="alert">
        <p className="m-0">
          {translate("Penempelan logo gagal. Master tetap aman.")}{" "}
          <a href={`#/jobs/${jobId}`}>{translate("Lihat job")}</a>
        </p>
        {again}
      </div>
    );
  }
  return (
    <p className="text-warn font-bold" role="status">
      {translate("Logo sedang ditempel. Muat ulang sebentar lagi untuk menyetujui.")}
    </p>
  );
}

function readinessReason(destination: Schemas["DestinationOut"]): string {
  if (destination.readiness === "disabled") return translate("Tujuan nonaktif");
  if (destination.readiness === "credential_rejected") {
    return translate("Token ditolak atau kedaluwarsa");
  }
  // Either the Zernio key or the chosen account is missing; both are fixed in the same place.
  if (destination.platform === "tiktok") return translate("Zernio belum tersambung");
  return translate("Kredensial belum terhubung");
}

/** The targets of a profile or schedule: none means the preset decides. */
export function TargetChecks({
  name,
  destinations,
  selected,
}: {
  name: string;
  destinations: Schemas["DestinationOut"][];
  selected: string[];
}) {
  const unknown = selected.filter((id) => !destinations.some((d) => d.id === id));
  if (!destinations.length && !unknown.length) return null;
  return (
    <fieldset className="wide">
      <legend>{translate("Tujuan publikasi")}</legend>
      {destinations.map((destination) => (
        <label key={destination.id} className="flex min-h-11 items-center gap-2">
          <input
            type="checkbox"
            name={name}
            value={destination.id}
            defaultChecked={selected.includes(destination.id)}
          />
          <span>
            {destination.label} ({PLATFORMS[destination.platform] ?? destination.platform})
            {destination.platform === "tiktok" && destination.account_id && (
              <small className="muted">
                {" · "}
                {translate("Akun {account}", { account: destination.account_id })}
              </small>
            )}
            {destination.readiness !== "ready" && (
              <small className="text-warn">
                {" "}
                {translate("Tujuan belum siap")}: {readinessReason(destination)}
              </small>
            )}
          </span>
        </label>
      ))}
      {unknown.map((id) => (
        <label key={id} className="flex min-h-11 items-center gap-2">
          <input type="checkbox" name={name} value={id} defaultChecked />
          <span>{id}</span>
        </label>
      ))}
      <p className="muted m-0 text-sm">
        {translate("Tanpa pilihan: ikuti format.")}{" "}
        <a href="#/pengaturan/publikasi">
          {translate("Perbaiki akun atau tujuan di Pengaturan → Publikasi")}
        </a>
      </p>
    </fieldset>
  );
}
