import type { ReactNode } from "react";
import type { Schemas } from "../api/client";
import { elapsed } from "./format";
import { translate } from "./i18n";
import { Icon } from "./icons";
import type { Tone } from "./labels";

type Progress = Schemas["Progress"];

/** The steps of a Studio Video in order; the server says which one it is on. */
const STEPS: [Progress["step"], string][] = [
  ["script", "Naskah"],
  ["visual", "Visual"],
  ["package", "Paket"],
  ["render", "Narasi dan render"],
  ["qc", "QC"],
  ["publish", "Publikasi"],
];

const STATES: Record<Progress["state"], [string, Tone, string]> = {
  queued: ["Antre", "plain", "ring"],
  working: ["Dikerjakan", "busy", "spinner"],
  waiting_owner: ["Menunggu Anda", "warn", "shield"],
  held: ["Ditahan", "warn", "pause"],
  failed: ["Gagal", "bad", "warning"],
  rejected: ["Ditolak", "bad", "warning"],
};

const PHASES: Record<string, string> = {
  stage: "Menyiapkan berkas",
  speak: "Membuat narasi",
  narrate: "Membuat narasi",
  render: "Merender gambar",
  mix: "Mencampur suara",
  verify: "Memeriksa hasil",
};

function stateText(progress: Progress): string {
  const phase = progress.phase ? PHASES[progress.phase] : undefined;
  return `${translate(phase ?? STATES[progress.state][0])} · ${elapsed(progress.elapsed_seconds)}`;
}

/** One table cell: the step, its place in the order, and how long it has been in this state. */
export function StageBadge({ progress }: { progress: Progress }) {
  const index = STEPS.findIndex(([key]) => key === progress.step);
  const [, tone, icon] = STATES[progress.state];
  return (
    <div className={`phase ${tone}`}>
      <Icon name={icon} size={18} />
      <span className="phase-title">
        {translate(STEPS[index]?.[1] ?? progress.step)}{" "}
        <small className="muted">
          {translate("langkah {step} dari {total}", { step: index + 1, total: STEPS.length })}
        </small>
      </span>
      <span className="phase-detail">{stateText(progress)}</span>
    </div>
  );
}

/** All the steps, with the current one marked: the header of a Video's page. */
export function StageSteps({ progress }: { progress: Progress }) {
  const current = STEPS.findIndex(([key]) => key === progress.step);
  const [, tone, icon] = STATES[progress.state];
  return (
    <ol className="pipeline stages" tabIndex={0} aria-label={translate("Tahap pembuatan video")}>
      {STEPS.map(([key, label], index) => {
        const here = index === current;
        const passed = index < current;
        return (
          <li key={key} className={here ? tone : passed ? "good" : "plain"} aria-current={here ? "step" : undefined}>
            <span className="step">
              <Icon name={here ? icon : passed ? "check" : "ring"} size={16} />
              {translate(label)}
            </span>
            <span className="step-status">
              {here ? stateText(progress) : translate(passed ? "Selesai" : "Belum")}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** Studio work the engine has no job for yet; a request has no page until its script is written. */
export function StageList({
  items,
  action,
}: {
  items: Schemas["InProgressRow"][];
  action?: (item: Schemas["InProgressRow"]) => ReactNode;
}) {
  return (
    <ul className="stage-list">
      {items.map((item) => (
        <li key={item.video_id ?? item.request_id}>
          <span>
            {item.video_id ? (
              <a href={`#/studio/${encodeURIComponent(item.video_id)}`}>{item.title}</a>
            ) : (
              <strong>{item.title}</strong>
            )}
            <small className="block muted" translate={item.video_id ? "no" : undefined}>
              {item.video_id ?? translate("Video bisa dibuka setelah naskahnya selesai")}
            </small>
          </span>
          <StageBadge progress={item.progress} />
          {action?.(item)}
        </li>
      ))}
    </ul>
  );
}
