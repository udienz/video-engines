/** A published video on another platform: prepare its protected copy, then review and approve. */
import { useCallback } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { useAct } from "../useAct";
import { PLATFORMS } from "./PublicationTargets";

export function OtherPlatforms({ videoId }: { videoId: string }) {
  const found = useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/videos/{video_id}/other-platforms", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
    false,
  );
  const { busy, error, run } = useAct(found.reload);
  return (
    <section aria-label={translate("Platform lain")}>
      <h3>{translate("Platform lain")}</h3>
      <Loaded resource={found} what={translate("platform lain")}>
        {(info) => {
          const open = info.targets.filter((target) => target.state !== "done");
          const prepare = () =>
            run(() =>
              unwrap(
                api.POST("/v1/owner/protection/sources/{artifact_id}", {
                  params: { path: { artifact_id: info.published_artifact_id ?? "" } },
                }),
              ),
            );
          if (!info.targets.length) {
            return (
              <p className="muted">
                {translate("Brand ini belum punya tujuan lain.")}{" "}
                <a href="#/pengaturan/publikasi">{translate("Siapkan tujuan di Pengaturan")}</a>
              </p>
            );
          }
          return (
            <>
              <ul className="m-0 grid list-none gap-1.5 p-0">
                {info.targets.map((target) => (
                  <li key={target.platform}>
                    <strong>{PLATFORMS[target.platform] ?? target.platform}</strong> {target.label}{" "}
                    <span className={`badge ${target.state === "ready" ? "good" : "plain"}`}>
                      {target.state === "done"
                        ? translate("Sudah diserahkan")
                        : target.state === "ready"
                          ? translate("Siap")
                          : translate("Tujuan belum siap")}
                    </span>
                  </li>
                ))}
              </ul>
              {open.length > 0 && info.protection === "needed" && (
                <>
                  <p>{translate("Video ini terbit tanpa logo. Buat salinan berlogo dari master; master tidak diubah.")}</p>
                  <Button variant="outline" disabled={busy} onClick={() => void prepare()}>
                    {translate("Siapkan salinan berlogo")}
                  </Button>
                </>
              )}
              {open.length > 0 && info.protection === "running" && (
                <p role="status">
                  {translate("Salinan berlogo sedang dibuat.")}{" "}
                  <Button variant="outline" onClick={found.reload}>
                    {translate("Muat ulang")}
                  </Button>
                </p>
              )}
              {open.length > 0 && info.protection === "failed" && (
                <>
                  <p className="failure" role="alert">
                    {translate("Penempelan logo gagal. Master tetap aman.")}
                  </p>
                  <Button variant="outline" disabled={busy} onClick={() => void prepare()}>
                    {translate("Coba lagi")}
                  </Button>
                </>
              )}
              {open.length > 0 && info.protection === "waiting_logo" && (
                <p className="failure" role="status">
                  <a href="#/pengaturan/proteksi">{translate("Unggah logo")}</a>
                </p>
              )}
              {open.length > 0 && info.review_artifact_id && (
                <p>
                  <a href={`#/qc/${info.review_artifact_id}`}>{translate("Tinjau dan setujui")}</a>
                </p>
              )}
              {error && <Failure error={error} />}
            </>
          );
        }}
      </Loaded>
    </section>
  );
}
