/** TikTok choices per target, computed and validated by the server preview. */
import { useId } from "react";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { Schemas } from "../../api/client";
import { wib } from "../format";
import { translate } from "../i18n";
import { Code, Failure } from "../parts";
import { newTikTokChoice, type TikTokChoice } from "./publishPlan";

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

function TargetPlan({
  target,
  choice,
  view,
  onChange,
}: {
  target: Schemas["Target"];
  choice: TikTokChoice;
  view?: Schemas["TargetPlanView"];
  onChange: (next: TikTokChoice) => void;
}) {
  const modeId = useId();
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
  return (
    <fieldset className="grid gap-2 rounded-md border p-3">
      <legend className="font-bold">TikTok · {name}</legend>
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
          <label htmlFor={modeId}>{translate("Mode TikTok {name}", { name })}</label>
          <NativeSelect
            id={modeId}
            value={choice.mode}
            onChange={(event) =>
              onChange({ ...choice, mode: event.target.value as TikTokChoice["mode"] })
            }
          >
            <option value="">{translate("Pilih mode TikTok…")}</option>
            <option value="public">{translate("Publik")}</option>
            <option value="draft">{translate("Kirim draft (upload_to_draft)")}</option>
          </NativeSelect>
        </div>
        <div className="field">
          <label htmlFor={aiId}>{translate("Label konten AI {name}", { name })}</label>
          <NativeSelect
            id={aiId}
            value={choice.ai_generated}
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
            {view.mode === "public"
              ? translate("Publik")
              : view.mode === "draft"
                ? translate("Draft")
                : translate("mode belum dipilih")}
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
            ].includes(issue.code ?? ""),
          ) && (
            <p className="m-0">
              {translate("Perbaiki akun, izin, atau origin media TikTok di")}{" "}
              <a href="#/pengaturan/publikasi">{translate("Pengaturan → Publikasi")}</a>.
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
  targets: Schemas["Target"][];
  choices: Record<string, TikTokChoice>;
  views: Record<string, Schemas["TargetPlanView"]>;
  loading: boolean;
  error?: Error;
  onChange: (destinationId: string, next: TikTokChoice) => void;
}) {
  const active = targets.filter((target) => target.destination_id && target.state !== "done");
  if (active.length === 0) return null;
  return (
    <section className="grid gap-2" aria-label={translate("Rencana TikTok")}>
      <p className="m-0 font-bold">{translate("Tujuan TikTok: mode dan label")}</p>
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
