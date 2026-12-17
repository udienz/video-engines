import { useEffect, useRef, useState } from "react";
import { api, unwrap } from "../../api/client";
import type { Job } from "./api";

const TERMINAL = new Set(["succeeded", "failed", "cancelled", "needs_action"]);

/**
 * Follow one job until it settles. `onSettled` runs once, from the poll itself, so a page can
 * refresh what the job produced without watching a state it just set.
 */
export function useJobWatch(jobId: string | undefined, onSettled?: (job: Job) => void) {
  const settled = useRef(onSettled);
  useEffect(() => {
    settled.current = onSettled;
  });
  const [state, setState] = useState<{ id?: string; job?: Job; error?: Error }>({});

  useEffect(() => {
    if (!jobId) return;
    let live = true;
    let timer = 0;
    let reported = false;
    const read = async () => {
      try {
        const next = await unwrap(
          api.GET("/v1/owner/visual-assets/work/jobs/{job_id}", { params: { path: { job_id: jobId } } }),
        );
        if (!live) return;
        setState({ id: jobId, job: next });
        if (TERMINAL.has(next.status)) {
          if (!reported) {
            reported = true;
            settled.current?.(next);
          }
          return;
        }
        timer = window.setTimeout(read, 2500);
      } catch (caught) {
        if (live) setState({ id: jobId, error: caught as Error });
      }
    };
    void read();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [jobId]);

  const fresh = state.id === jobId;
  return { job: fresh ? state.job : undefined, error: fresh ? state.error : undefined };
}
