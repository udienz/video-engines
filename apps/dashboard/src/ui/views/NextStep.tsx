import { useCallback, useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { api, ApiError, unwrap } from "../../api/client";
import { Failure } from "../parts";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { fromStudio, nextStep, WAITING_LABEL, type NextStep, type VideoState } from "../nextStep";

/** What is happening to the Video now, who it waits for, and what the owner can do. */
export function NextStepPanel({ step, videoId, children }: { step: NextStep; videoId: string; children?: ReactNode }) {
  const id = useId();
  return (
    <section className="panel" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>{translate("Langkah berikutnya")}</h2>
      <p>{step.now}</p>
      <p>
        {translate("Menunggu:")}{" "}
        <span className={`badge ${step.waiting === "owner" ? "warn" : step.waiting === "none" ? "plain" : "busy"}`}>
          {translate(WAITING_LABEL[step.waiting])}
        </span>
      </p>
      {step.actions.includes("open_editorial") && (
        <div className="actions">
          <a href={`https://github.com/udienz/video-editorial/tree/main/videos/${encodeURIComponent(videoId)}`}>
            {translate("Buka sumber di Video Editorial")}
          </a>
          <a href={`https://github.com/udienz/video-editorial/issues/new?title=${encodeURIComponent(translate("Permintaan adopsi Studio untuk {video}", { video: videoId }))}`}>
            {translate("Minta adopsi lewat GitHub")}
          </a>
        </div>
      )}
      {step.actions.includes("open_audit") && (
        <a href={`#/audit/studio_video/${encodeURIComponent(videoId)}`}>{translate("Riwayat audit video")}</a>
      )}
      {children}
    </section>
  );
}

/**
 * The next step of a Video shown outside Studio (the inventory). A Studio Video links to its
 * Studio page, where the actions are; any other Video gets the step from what the inventory knows.
 */
export function VideoNextStep({ videoId, fallback }: { videoId: string; fallback: VideoState }) {
  const studio = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  // Until Studio answers, say nothing rather than a Git hint that may be wrong.
  if (!studio.data && !studio.error) return null;
  if (studio.error && !(studio.error instanceof ApiError && studio.error.status === 404 && studio.error.code === "studio.video_not_found")) {
    return <Failure error={studio.error} onRetry={studio.reload} />;
  }
  if (!studio.data || studio.error || studio.data.owner === "git") {
    return <NextStepPanel videoId={videoId} step={nextStep(fallback)} />;
  }
  const step = nextStep(fromStudio(studio.data));
  const tab = step.actions.includes("open_publish") ? "?tab=terbit" : "";
  return (
    <NextStepPanel videoId={videoId} step={step}>
      <p>
        <Button asChild className="no-underline">
          <a href={`#/studio/${encodeURIComponent(videoId)}${tab}`}>{translate("Buka di Studio")}</a>
        </Button>
      </p>
    </NextStepPanel>
  );
}
