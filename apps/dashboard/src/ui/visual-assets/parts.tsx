import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useJobWatch } from "./watch";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure } from "../parts";
import {
  versionContentUrl,
  previewContentUrl,
  previewKind,
  type VersionDetail,
  type Preview,
} from "./api";

/** A state as words first; the colour only repeats what the word says. */
export function VaBadge({ label, tone }: { label: string; tone: string }) {
  return <span className={`badge ${tone}`}>{label}</span>;
}

/** Read the page again; the visual pages never poll, so this is how a person asks for news. */
export function Refresh({ onRefresh }: { onRefresh: () => void }) {
  return (
    <Button variant="outline" type="button" onClick={onRefresh}>
      {translate("Segarkan")}
    </Button>
  );
}

/** A short label/value pair; long values wrap rather than overflow. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="va-facts">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A still or a clip the renderer produced, with the file kept available for download. */
export function PreviewFiles({ job }: { job: Preview }) {
  const video = job.video_artifact_id ? previewContentUrl(job.job_id, "video") : undefined;
  const poster = job.poster_artifact_id ? previewContentUrl(job.job_id, "poster") : undefined;
  const contact = job.contact_artifact_id ? previewContentUrl(job.job_id, "contact") : undefined;
  return (
    <div className="va-stage">
      {video && (
        <video src={video} controls loop muted playsInline poster={poster}>
          <a href={video}>{translate("Unduh cuplikan pratinjau")}</a>
        </video>
      )}
      {!video && poster && <img src={poster} alt={translate("Poster pratinjau hasil render")} />}
      {!video && !poster && (
        <p className="va-stage-note">
          {translate("Pratinjau ini belum punya berkas yang bisa ditampilkan. Lihat log job untuk alasannya.")}
        </p>
      )}
      <p className="va-stage-note">
        {job.seconds
          ? translate("Cuplikan {seconds} detik, hasil worker render.", { seconds: job.seconds.toFixed(1) })
          : translate("Cuplikan hasil worker render.")}
        {job.stills_unavailable
          ? translate(" Poster dan contact sheet tidak tersedia: {reason}.", { reason: job.stills_unavailable })
          : ""}
      </p>
      <div className="actions">
        {video && (
          <Button asChild variant="outline">
            <a href={video} download={`preview-${job.job_id}.mp4`}>
              {translate("Unduh cuplikan")}
            </a>
          </Button>
        )}
        {poster && (
          <Button asChild variant="outline">
            <a href={poster} download={`poster-${job.job_id}.png`}>
              {translate("Unduh poster")}
            </a>
          </Button>
        )}
        {contact && (
          <Button asChild variant="outline">
            <a href={contact} download={`contact-${job.job_id}.png`}>
              {translate("Unduh contact sheet")}
            </a>
          </Button>
        )}
        {contact && (
          <a href={contact} target="_blank" rel="noreferrer">
            {translate("Buka contact sheet")}
          </a>
        )}
      </div>
      {contact && <img
        src={contact}
        alt={translate("Contact sheet: potongan bingkai dari cuplikan pratinjau")}
      />}
    </div>
  );
}

/** The newest finished preview of a version, if any, loaded once the page opens. */
function useLatestPreview(versionId: string, reloadToken: number) {
  const load = useCallback(() => latestPreview(versionId), [versionId]);
  const resource = useResource(load, false);
  const { reload } = resource;
  useEffect(() => {
    if (reloadToken > 0) reload();
  }, [reloadToken, reload]);
  return resource;
}

/** `undefined` when this version has no preview yet; the API says so with a stable code. */
async function latestPreview(versionId: string): Promise<Preview | undefined> {
  try {
    return await unwrap(
      api.GET("/v1/owner/visual-assets/work/versions/{version_id}/preview", {
        params: { path: { version_id: versionId } },
      }),
    );
  } catch (caught) {
    if ((caught as { code?: string }).code === "visual.preview_not_found") return undefined;
    throw caught;
  }
}

/**
 * The playground stage for one version: what it looks like now, the controls the renderer takes,
 * and the clip it produced. Nothing here pretends a control exists when the renderer has none.
 */
export function PreviewPanel({ version }: { version: VersionDetail }) {
  const kind = previewKind(version.format);
  const [text, setText] = useState("");
  const [force, setForce] = useState(false);
  const [started, setStarted] = useState<string>();
  const [turn, setTurn] = useState(0);
  const latest = useLatestPreview(version.id, turn);
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);
  const { job, error: watchError } = useJobWatch(started, () => {
    setBusy(false);
    setTurn((value) => value + 1);
  });

  if (kind === "none") {
    return (
      <p className="muted">
        {translate("Format {format} belum punya pratinjau yang bisa dirender. Unduh berkasnya lewat tautan di atas.", {
          format: version.format ?? "",
        })}
      </p>
    );
  }

  const preview = latest.data;
  const running = busy || (job !== undefined && !["succeeded", "failed", "cancelled", "needs_action"].includes(job.status));
  const shown = preview?.status === "succeeded" ? preview : undefined;

  async function start() {
    setBusy(true);
    setError(undefined);
    setStarted(undefined);
    try {
      const queued = await unwrap(
        api.POST("/v1/owner/visual-assets/work/versions/{version_id}/preview", {
          params: { path: { version_id: version.id } },
          body: { params: text.trim() ? { screen_text: text.trim() } : {}, force },
        }),
      );
      setStarted(queued.job_id);
    } catch (caught) {
      setError(caught as Error);
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-3">
      {shown ? (
        <PreviewFiles job={shown} />
      ) : latest.data ? (
        <p className="va-stage-note" role="status">
          {translate(
            "Pratinjau terakhir berstatus {status}{reason}. Render ulang untuk mencoba lagi.",
            {
              status: latest.data.status,
              reason: latest.data.reason ? ` (${latest.data.reason})` : "",
            },
          )}
        </p>
      ) : (
        <p className="va-stage-note" role="status">
          {translate("Belum ada pratinjau untuk versi ini. Render satu untuk melihat hasil renderer sebenarnya.")}
        </p>
      )}
      <form
        className="va-form"
        onSubmit={(event) => {
          event.preventDefault();
          void start();
        }}
      >
        <label className="wide">
          <span>{translate("Teks di layar (opsional)")}</span>
          <input
            type="text"
            maxLength={300}
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder={`${version.id.slice(0, 8)}`}
          />
        </label>
        <label className="flex-row items-center gap-2">
          <span className="flex items-center gap-2">
            <input type="checkbox" checked={force} onChange={(event) => setForce(event.target.checked)} />
            {translate("Render ulang walau sudah ada")}
          </span>
        </label>
        <div className="wide actions">
          <Button type="submit" disabled={running}>
            {running
              ? translate("Merender…")
              : shown
                ? translate("Render ulang")
                : translate("Render pratinjau")}
          </Button>
          {job && (
            <span role="status">
              Job {translate(KIND_JOB_TEXT[job.status] ?? job.status)}
              {job.reason ? ` · ${job.reason}` : ""}
            </span>
          )}
        </div>
      </form>
      {error && <Failure error={error} />}
      {watchError && <Failure error={watchError} />}
      {job?.status === "failed" && (
        <p className="failure" role="alert">
          {translate("Pratinjau gagal.")}{" "}
          {String((job.result as { error?: { detail?: unknown } }).error?.detail ?? "")}{" "}
          <Code>{job.reason ?? "visual.preview_failed"}</Code>
        </p>
      )}
      <p className="va-stage-note">
        {translate(
          "Pratinjau memakai worker render yang sama dengan produksi; hasilnya cuplikan {kind}. Kontrol kamera dan material mengikuti apa yang sudah didukung renderer untuk format ini.",
          { kind: kind === "3d" ? translate("model 3D") : translate("komposisi 2D") },
        )}
      </p>
    </div>
  );
}

const KIND_JOB_TEXT: Record<string, string> = {
  queued: "menunggu antrean",
  running: "sedang berjalan",
  paused: "dijeda",
  needs_action: "perlu tindakan",
  succeeded: "selesai",
  failed: "gagal",
  cancelled: "dibatalkan",
};

/** A small inline link to a version's own image, when it has one. */
export function VersionStill({ version, alt }: { version: VersionDetail; alt: string }) {
  if (previewKind(version.format) !== "2d") return null;
  return <img src={versionContentUrl(version.id)} alt={alt} loading="lazy" />;
}

/** The last finished preview of a version, as a still or a clip; a note when there is none. */
export function SavedPreview({ versionId, alt }: { versionId: string; alt: string }) {
  const load = useCallback(() => latestPreview(versionId), [versionId]);
  const resource = useResource(load, false);
  const preview = resource.data;
  if (resource.error) return <Failure error={resource.error} />;
  if (!preview || preview.status !== "succeeded") {
    return <p className="va-stage-note">{translate("Belum ada pratinjau hasil render untuk versi ini.")}</p>;
  }
  if (preview.poster_artifact_id) {
    return <img src={previewContentUrl(preview.job_id, "poster")} alt={alt} />;
  }
  // The figure enters during the first second, so a paused preview rests after it.
  return (
    <video src={`${previewContentUrl(preview.job_id, "video")}#t=1`} controls muted playsInline aria-label={alt} />
  );
}
