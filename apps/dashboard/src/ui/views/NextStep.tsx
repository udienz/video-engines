import { useCallback, useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { fromStudio, nextStep, WAITING_LABEL, type NextStep, type VideoState } from "../nextStep";

/** What is happening to the Video now, who it waits for, and what the owner can do. */
export function NextStepPanel({ step, children }: { step: NextStep; children?: ReactNode }) {
  const id = useId();
  return (
    <section className="panel" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>Langkah berikutnya</h2>
      <p>{step.now}</p>
      <p>
        Menunggu:{" "}
        <span className={`badge ${step.waiting === "owner" ? "warn" : step.waiting === "none" ? "plain" : "busy"}`}>
          {WAITING_LABEL[step.waiting]}
        </span>
      </p>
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
  const owned = studio.data && studio.data.owner !== "git" ? studio.data : undefined;
  if (!owned) return <NextStepPanel step={nextStep(fallback)} />;
  const step = nextStep(fromStudio(owned));
  const tab = step.actions.includes("open_publish") ? "?tab=terbit" : "";
  return (
    <NextStepPanel step={step}>
      <p>
        <Button asChild className="no-underline">
          <a href={`#/studio/${encodeURIComponent(videoId)}${tab}`}>Buka di Studio</a>
        </Button>
      </p>
    </NextStepPanel>
  );
}
