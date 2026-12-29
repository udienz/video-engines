/** A published video on another platform: prepare its protected copy, then review and approve. */
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { useAct } from "../useAct";
import { PLATFORMS } from "./PublicationTargets";

type ManualExport = Schemas["ManualExportOut"];
type ManualDocument = {
  caption?: string;
  checklist?: string[];
  issues?: { code?: string; message?: string; action?: string; warning?: boolean }[];
};

/** Manual TikTok upload evidence: separate from API publications, never a PUBLISHED result. */
function ManualTikTok({
  videoId,
  artifactId,
  destinationId,
  destinationLabel,
}: {
  videoId: string;
  artifactId: string;
  destinationId: string;
  destinationLabel: string | null;
}) {
  const [exports, setExports] = useState<ManualExport[]>([]);
  const [preview, setPreview] = useState<ManualDocument | null>(null);
  const [copied, setCopied] = useState(false);
  const load = useCallback(() => {
    unwrap(
      api.GET("/v1/owner/tiktok/manual-exports", {
        params: { query: { artifact_id: artifactId, destination_id: destinationId } },
      }),
    ).then(setExports, () => undefined);
  }, [artifactId, destinationId]);
  useEffect(load, [load]);
  const { busy, error, run } = useAct(load);
  const active = exports.find((item) => item.state === "AWAITING") ??
    exports.find((item) => item.state === "CONFIRMED");
  const document = (active?.document ?? preview ?? null) as ManualDocument | null;
  const caption = document?.caption ?? "";
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(caption);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  const previewDocument = () =>
    run(async () => {
      const found = await unwrap(
        api.GET("/v1/owner/tiktok/manual-export-preview", {
          params: { query: { artifact_id: artifactId, destination_id: destinationId } },
        }),
      );
      setPreview(found.document as ManualDocument);
    });
  const start = () =>
    run(async () => {
      await unwrap(
        api.POST("/v1/owner/tiktok/manual-exports", {
          body: {
            artifact_id: artifactId,
            destination_id: destinationId,
            video_id: videoId,
          },
        }),
      );
      setPreview(null);
      load();
    });
  const confirm = (id: string) =>
    run(async () => {
      await unwrap(
        api.POST("/v1/owner/tiktok/manual-exports/{export_id}/confirm", {
          params: { path: { export_id: id } },
          body: { note: null },
        }),
      );
      load();
    });
  const cancel = (id: string) =>
    run(async () => {
      await unwrap(
        api.POST("/v1/owner/tiktok/manual-exports/{export_id}/cancel", {
          params: { path: { export_id: id } },
        }),
      );
      load();
    });
  const name = destinationLabel ?? destinationId;
  return (
    <div className="grid gap-2 rounded-md border p-3" aria-label={translate("Ekspor manual TikTok {name}", { name })}>
      <h4 className="m-0">{translate("Ekspor manual TikTok · {name}", { name })}</h4>
      <p className="muted m-0 text-sm">
        {translate(
          "Unduhan ini tidak membuat status PUBLISHED. Ekspor manual dicatat sebagai bukti terpisah dari API.",
        )}
      </p>
      {active?.state === "AWAITING" && (
        <p className="m-0" role="status">
          {translate("Menunggu konfirmasi; pengiriman lewat API ditahan sampai ekspor ini dikonfirmasi atau dibatalkan.")}
        </p>
      )}
      {active?.state === "CONFIRMED" && (
        <p className="m-0" role="status">
          {translate("Sudah dikonfirmasi manual; pengiriman ulang lewat API diblokir untuk video ini.")}
        </p>
      )}
      {document && (
        <>
          {caption && (
            <div className="grid gap-1">
              <div className="actions">
                <Button variant="outline" type="button" onClick={() => void copy()}>
                  {copied ? translate("Tersalin.") : translate("Salin caption")}
                </Button>
              </div>
              <pre className="m-0 rounded-md border bg-muted p-3 text-sm break-words whitespace-pre-wrap">
                {caption}
              </pre>
            </div>
          )}
          {document.checklist && document.checklist.length > 0 && (
            <fieldset className="m-0 grid gap-1 border-0 p-0">
              <legend className="font-bold">{translate("Checklist label manual")}</legend>
              {document.checklist.map((item) => (
                <label key={item} className="flex min-h-11 items-center gap-2">
                  <input type="checkbox" />
                  <span>{translate(item)}</span>
                </label>
              ))}
            </fieldset>
          )}
        </>
      )}
      <div className="actions">
        {!active && !preview && (
          <Button variant="outline" type="button" disabled={busy} onClick={() => void previewDocument()}>
            {translate("Lihat pratinjau ekspor")}
          </Button>
        )}
        {!active && (
          <Button variant="outline" type="button" disabled={busy} onClick={() => void start()}>
            {translate("Mulai ekspor manual")}
          </Button>
        )}
        {active && (
          <a
            href={`/api/v1/owner/tiktok/manual-exports/${active.id}/download`}
            download
            className="inline-flex min-h-11 items-center"
          >
            {translate("Unduh MP4")}
          </a>
        )}
        {active?.state === "AWAITING" && (
          <>
            <Button variant="outline" type="button" disabled={busy} onClick={() => void confirm(active.id)}>
              {translate("Konfirmasi sudah diunggah")}
            </Button>
            <Button variant="outline" type="button" disabled={busy} onClick={() => void cancel(active.id)}>
              {translate("Batalkan")}
            </Button>
          </>
        )}
      </div>
      {error && <Failure error={error} />}
    </div>
  );
}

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
          const exportArtifact = info.review_artifact_id ?? info.published_artifact_id;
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
              {exportArtifact &&
                info.targets
                  .filter((target) => target.platform === "tiktok" && target.destination_id)
                  .map((target) => (
                    <ManualTikTok
                      key={target.destination_id}
                      videoId={videoId}
                      artifactId={exportArtifact}
                      destinationId={target.destination_id as string}
                      destinationLabel={target.label}
                    />
                  ))}
              {error && <Failure error={error} />}
            </>
          );
        }}
      </Loaded>
    </section>
  );
}
