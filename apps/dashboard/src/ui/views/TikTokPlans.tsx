/** TikTok choices per target, computed and validated by the server preview. */
import { useId } from "react";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { wib } from "../format";
import { translate } from "../i18n";
import { Code, Failure } from "../parts";
import { PLATFORMS, youtubeAudience } from "./PublicationTargets";
import {
  effectiveAiLabel,
  newTikTokChoice,
  zernioMissing,
  type TikTokChoice,
  type ZernioTarget,
  type ZernioTargetPlanView,
} from "./publishPlan";

type Issue = {
  code?: string;
  field?: string;
  message?: string;
  actual?: unknown;
  limit?: unknown;
  action?: string;
  warning?: boolean;
};

const issueOf = (value: Record<string, unknown>): Issue => value as Issue;

function issueLine(issue: Issue): string {
  const where = issue.field ? `${issue.field}: ` : "";
  const action = issue.action ? ` — ${issue.action}` : "";
  return `${where}${issue.message ?? issue.code ?? ""}${action}`;
}

/** Readable audience label for the value Z4 stores in the snapshot. */
export function audienceLabel(audience: string | null | undefined): string {
  if (!audience) return translate("belum dipilih");
  if (audience === "PUBLIC_TO_EVERYONE") return translate("Publik (semua orang)");
  if (audience === "SELF_ONLY" || audience === "private") return translate("Hanya Anda");
  return audience;
}

function TargetPlan({
  target,
  choice,
  view,
  onChange,
}: {
  target: ZernioTarget;
  choice: TikTokChoice;
  view?: ZernioTargetPlanView;
  onChange: (next: TikTokChoice) => void;
}) {
  const aiId = useId();
  const commentId = useId();
  const duetId = useId();
  const stitchId = useId();
  const organicId = useId();
  const brandedId = useId();
  const coverId = useId();
  const name = target.label ?? target.destination_id ?? target.platform;
  const issues = (view?.issues ?? []).map(issueOf);
  const blocking = issues.filter((issue) => !issue.warning);
  const identity = view?.identity;
  const binding = view?.zernio_binding;
  const interactions = view?.interactions;
  const disclosure = view?.disclosure;
  const cover = view?.cover;
  const capabilities = view?.capabilities;
  const restriction: string[] = [];
  const publicUnsupported = capabilities?.supports_public === false;
  if (publicUnsupported) {
    restriction.push(
      translate(
        "Akun ini tidak mendukung posting publik. Pengiriman Zernio hanya mendukung posting publik dan diblokir sampai akun mendukungnya.",
      ),
    );
  }
  if (typeof capabilities?.max_video_duration_sec === "number") {
    restriction.push(
      translate("Durasi maksimum {seconds} detik.", { seconds: capabilities.max_video_duration_sec }),
    );
  }
  return (
    <fieldset className="grid gap-2 rounded-md border p-3">
      <legend className="font-bold">TikTok · {name}</legend>
      <p className="m-0 text-sm" role="status">
        <strong>{translate("Penyedia: {provider}", { provider: "Zernio" })}</strong>
        {view?.contract_version && (
          <>
            {" "}· {translate("Kontrak {version}", { version: view.contract_version })}
          </>
        )}
        {!view && ` · ${translate("menunggu pratinjau server")}`}
      </p>
      {identity && (
        <p className="muted m-0 break-words text-sm">
          {translate("Identitas akun:")}{" "}
          {identity.username ? `@${identity.username}` : identity.account_id ?? translate("belum diketahui")}
          {identity.display_name ? ` (${identity.display_name})` : ""}
          {identity.profile_name ? ` · ${translate("Profil {name}", { name: identity.profile_name })}` : ""}
          {identity.profile_id && (
            <>
              {" "}· <Code>{identity.profile_id}</Code>
            </>
          )}
          {identity.account_id && (
            <>
              {" "}· <Code>{identity.account_id}</Code>
            </>
          )}
        </p>
      )}
      {binding && (binding.profile_id || binding.account_id) && (
        <p className="muted m-0 break-words text-sm">
          {translate("Ikatan profil:")} <Code>{binding.profile_id ?? "–"}</Code> ·{" "}
          {translate("akun:")} <Code>{binding.account_id ?? "–"}</Code>
        </p>
      )}
      {view && (
        <p className="muted m-0 break-words text-sm">
          {translate("Audiens: {audience}", { audience: audienceLabel(view.audience) })}
          {" · "}
          {translate("Zona waktu jadwal: WIB (UTC+7)")}
          {" · "}
          {translate("Sampul: {cover}", {
            cover:
              typeof cover?.thumbnail_offset_ms === "number"
                ? `${cover.thumbnail_offset_ms} ms`
                : translate("ikuti bawaan editorial"),
          })}
        </p>
      )}
      {view && (
        <p className="muted m-0 break-words text-sm">
          {translate("Interaksi:")}{" "}
          {translate("komentar {value}", {
            value:
              (interactions?.allow_comment ?? !interactions?.disable_comment)
                ? translate("aktif")
                : translate("nonaktif"),
          })}
          {" · "}
          {translate("Duet {value}", {
            value:
              (interactions?.allow_duet ?? !interactions?.disable_duet)
                ? translate("aktif")
                : translate("nonaktif"),
          })}
          {" · "}
          {translate("Stitch {value}", {
            value:
              (interactions?.allow_stitch ?? !interactions?.disable_stitch)
                ? translate("aktif")
                : translate("nonaktif"),
          })}
          {" · "}
          {translate("Label AI: {value}", {
            value:
              view.disclosure?.ai_generated === null || view.disclosure?.ai_generated === undefined
                ? translate("belum dipilih")
                : view.disclosure?.ai_generated
                  ? translate("ya, buatan AI")
                  : translate("tidak"),
          })}
          {" · "}
          {translate("Deklarasi komersial: {value}", {
            value:
              disclosure?.brand_organic && disclosure?.branded_content
                ? translate("brand organic dan branded content")
                : disclosure?.brand_organic
                  ? translate("brand organic")
                  : disclosure?.branded_content
                    ? translate("branded content")
                    : translate("tidak ada"),
          })}
        </p>
      )}
      {restriction.length > 0 && (
        <p
          className={publicUnsupported ? "failure m-0 text-sm" : "muted m-0 text-sm"}
          role={publicUnsupported ? "alert" : undefined}
        >
          {translate("Pembatasan akun: {list}", { list: restriction.join(" ") })}
        </p>
      )}
      {view && (
        <p className="muted m-0 break-words text-sm">
          {translate("Akun {account}", { account: view.account_id ?? translate("belum tersambung") })}
          {view.account_remote_id && (
            <>
              {" "}
              · {translate("ID bisnis")} <Code>{view.account_remote_id}</Code>
            </>
          )}
        </p>
      )}
      <div className="fields">
        <div className="field">
          <label htmlFor={aiId}>{translate("Label konten AI {name}", { name })}</label>
          <NativeSelect
            id={aiId}
            value={effectiveAiLabel(choice, view)}
            onChange={(event) =>
              onChange({
                ...choice,
                ai_generated: event.target.value as TikTokChoice["ai_generated"],
              })
            }
          >
            <option value="">{translate("Pilih label AI…")}</option>
            <option value="yes">{translate("Ya, buatan AI")}</option>
            <option value="no">{translate("Tidak")}</option>
          </NativeSelect>
        </div>
        <div className="field">
          <label htmlFor={coverId}>{translate("Frame sampul TikTok {name} (ms)", { name })}</label>
          <Input
            id={coverId}
            type="number"
            inputMode="numeric"
            step={1}
            min={0}
            value={choice.thumbnail_offset_ms ?? ""}
            onChange={(event) =>
              onChange({
                ...choice,
                thumbnail_offset_ms:
                  event.target.value === "" ? undefined : Number(event.target.value),
              })
            }
          />
          <span className="muted">{translate("Kosong: ikuti bawaan editorial.")}</span>
        </div>
      </div>
      <div className="grid gap-1">
        <label className="flex min-h-11 items-center gap-2" htmlFor={organicId}>
          <input
            id={organicId}
            type="checkbox"
            checked={choice.brand_organic}
            onChange={(event) => onChange({ ...choice, brand_organic: event.target.checked })}
          />
          <span>{translate("Konten promosi brand sendiri (brand organic)")}</span>
        </label>
        <label className="flex min-h-11 items-center gap-2" htmlFor={brandedId}>
          <input
            id={brandedId}
            type="checkbox"
            checked={choice.branded_content}
            onChange={(event) => onChange({ ...choice, branded_content: event.target.checked })}
          />
          <span>{translate("Konten kerja sama berbayar (branded content)")}</span>
        </label>
        {choice.brand_organic && choice.branded_content && (
          <p className="text-warn m-0" role="status">
            {translate(
              "Keduanya aktif: TikTok menampilkan label kerja sama berbayar lebih dulu.",
            )}
          </p>
        )}
        <label className="flex min-h-11 items-center gap-2" htmlFor={commentId}>
          <input
            id={commentId}
            type="checkbox"
            checked={choice.allow_comment}
            onChange={(event) => onChange({ ...choice, allow_comment: event.target.checked })}
          />
          <span>{translate("Izinkan komentar")}</span>
        </label>
        <label className="flex min-h-11 items-center gap-2" htmlFor={duetId}>
          <input
            id={duetId}
            type="checkbox"
            checked={choice.allow_duet}
            onChange={(event) => onChange({ ...choice, allow_duet: event.target.checked })}
          />
          <span>{translate("Izinkan Duet")}</span>
        </label>
        <label className="flex min-h-11 items-center gap-2" htmlFor={stitchId}>
          <input
            id={stitchId}
            type="checkbox"
            checked={choice.allow_stitch}
            onChange={(event) => onChange({ ...choice, allow_stitch: event.target.checked })}
          />
          <span>{translate("Izinkan Stitch")}</span>
        </label>
      </div>
      {view && (
        <div className="grid gap-1 text-sm">
          <p className="m-0">
            <strong>{translate("Nilai efektif:")}</strong>{" "}
            {view.mode === "public" ? translate("Publik") : translate("mode belum dipilih")}
            {" · "}
            {translate("AI {value}", {
              value:
                view.ai_generated === null
                  ? translate("belum dipilih")
                  : view.ai_generated
                    ? translate("ya")
                    : translate("tidak"),
            })}
            {" · "}
            {translate("komentar {value}", {
              value: view.disable_comment ? translate("nonaktif") : translate("aktif"),
            })}
            {" · "}
            {translate("Duet {value}", {
              value: view.disable_duet ? translate("nonaktif") : translate("aktif"),
            })}
            {" · "}
            {translate("Stitch {value}", {
              value: view.disable_stitch ? translate("nonaktif") : translate("aktif"),
            })}
            {view.publish_at && ` · ${translate("jadwal {time}", { time: wib(view.publish_at) })}`}
          </p>
          <p className="muted m-0 break-words">
            {translate("Versi snapshot")} <Code>{view.snapshot_version.slice(0, 16)}</Code>
          </p>
          {view.caption && (
            <details>
              <summary>{translate("Caption TikTok yang dikirim (kredit dan footer termasuk)")}</summary>
              <pre className="m-0 mt-2 rounded-md border bg-muted p-3 text-sm break-words whitespace-pre-wrap">
                {view.caption}
              </pre>
            </details>
          )}
          {issues.length > 0 && (
            <ul
              className="m-0 grid list-none gap-1 p-0"
              aria-label={translate("Status TikTok {name}", { name })}
            >
              {issues.map((issue, index) => (
                <li
                  key={`${issue.code ?? "issue"}-${index}`}
                  className={issue.warning ? "muted" : "failure"}
                  role={issue.warning ? undefined : "alert"}
                >
                  {issueLine(issue)}
                </li>
              ))}
            </ul>
          )}
          {blocking.some((issue) =>
            [
              "tiktok.permission_missing",
              "tiktok.account_not_connected",
              "tiktok.media_origin_missing",
              "zernio.binding_brand_mismatch",
            ].includes(issue.code ?? ""),
          ) && (
            <p className="m-0">
              {translate("Perbaiki akun atau izin TikTok di")}{" "}
              <a href="#/pengaturan/publikasi">{translate("Pengaturan → Penerbitan")}</a>.
            </p>
          )}
        </div>
      )}
    </fieldset>
  );
}

export function TikTokPlans({
  targets,
  choices,
  views,
  loading,
  error,
  onChange,
}: {
  targets: ZernioTarget[];
  choices: Record<string, TikTokChoice>;
  views: Record<string, ZernioTargetPlanView>;
  loading: boolean;
  error?: Error;
  onChange: (destinationId: string, next: TikTokChoice) => void;
}) {
  const active = targets.filter(
    (target) =>
      target.platform === "tiktok" &&
      target.destination_id &&
      target.state !== "done" &&
      // Without an account there is nothing to choose; the summary above says so.
      !zernioMissing(target),
  );
  if (active.length === 0) return null;
  return (
    <section className="grid gap-2" aria-label={translate("Rencana TikTok")}>
      <p className="m-0 font-bold">{translate("Tujuan TikTok: label dan interaksi")}</p>
      <p className="muted m-0 text-sm" role="status">
        {loading
          ? translate("Menghitung ulang nilai efektif TikTok…")
          : translate("Nilai efektif dihitung server dari pilihan Anda dan hash berkas.")}
      </p>
      {active.map((target) => {
        const id = target.destination_id as string;
        const choice = choices[id] ?? newTikTokChoice();
        return (
          <TargetPlan
            key={id}
            target={target}
            choice={choice}
            view={views[id]}
            onChange={(next) => onChange(id, next)}
          />
        );
      })}
      {error && <Failure error={error} />}
    </section>
  );
}

/** What the one final click approves, stated right above the button. */
export function ApprovalConsent({
  id,
  targets,
  views,
  publishAt,
}: {
  id: string;
  targets: ZernioTarget[];
  views: Record<string, ZernioTargetPlanView>;
  publishAt: string;
}) {
  const tiktok = targets.filter((target) => target.platform === "tiktok");
  const branded = tiktok.some((target) => views[target.destination_id ?? ""]?.branded_content);
  return (
    <div id={id} className="grid gap-1 rounded-md border p-3 text-sm">
      <p className="m-0">
        {translate(
          "Dengan menekan tombol di bawah, Anda menyetujui video, caption, sampul, dan pilihan di atas untuk semua tujuan ini. Keputusan ini final.",
        )}
      </p>
      <ul className="m-0 pl-5">
        {targets.map((target) => {
          const view = views[target.destination_id ?? ""];
          const account = view?.identity?.username ? `@${view.identity.username}` : view?.account_id;
          return (
            <li key={target.destination_id}>
              {[
                PLATFORMS[target.platform] ?? target.platform,
                target.label,
                account,
                // YouTube has a privacy setting; the other two always post publicly.
                target.platform === "youtube"
                  ? youtubeAudience(target.privacy, publishAt !== "")
                  : translate("Publik"),
              ]
                .filter(Boolean)
                .join(" · ")}
              {target.platform === "youtube" && !publishAt && (
                <>
                  {". "}
                  <a href="#/pengaturan/publikasi">{translate("Ubah siapa yang bisa menonton")}</a>
                </>
              )}
            </li>
          );
        })}
      </ul>
      <p className="m-0">
        {publishAt
          ? translate("Jadwal: {time}", { time: wib(new Date(publishAt).toISOString()) })
          : translate("Jadwal: segera setelah disetujui")}
      </p>
      {tiktok.length > 0 && (
        <p className="m-0">
          {translate("Video tayang publik di TikTok, dan Anda juga menyetujui")}{" "}
          <a
            href="https://www.tiktok.com/legal/page/global/music-usage-confirmation/en"
            target="_blank"
            rel="noopener noreferrer"
          >
            {translate("Konfirmasi Penggunaan Musik")}
          </a>
          {branded && (
            <>
              {" "}
              {translate("dan")}{" "}
              <a
                href="https://www.tiktok.com/legal/page/global/bc-policy/en"
                target="_blank"
                rel="noopener noreferrer"
              >
                {translate("Kebijakan Konten Bermerek")}
              </a>
            </>
          )}
          .
        </p>
      )}
    </div>
  );
}
