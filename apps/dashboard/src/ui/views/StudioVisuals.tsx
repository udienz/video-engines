import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Loaded } from "../parts";
import {
  reasonText,
  resolutionLabel,
  resolutionTone,
  type VideoVisuals,
} from "../visual-assets/api";
import { VaBadge } from "../visual-assets/parts";
import { Paged } from "../Paged";

/**
 * How a need stands. A scene that asked for a drawing counts as covered on the server, so that it
 * never holds the Video; until its drawing exists it shows another picture, and the page says so.
 */
const standing = (item: VideoVisuals["requirements"][number]) =>
  item.resolution === "made" && item.category.startsWith("vector-") && item.demand_state === "open"
    ? { resolution: "capability_gap", reason: item.demand_reason, undrawn: true }
    : { resolution: item.resolution, reason: item.resolution_reason, undrawn: false };

/** The needs that no catalog model and no scene shows yet. */
const missing = (data: VideoVisuals): number =>
  data.requirements.filter((item) => {
    const { resolution, undrawn } = standing(item);
    return (item.required || undrawn) && resolutionTone(resolution) !== "good";
  }).length;

/** Which scenes of the last package show their 3D model or move, and why the others do not. */
function SceneModels({ models, summary }: { models: NonNullable<VideoVisuals["scene_models"]>; summary: string }) {
  const kept = models.filter((item) => !item.shown);
  return (
    <>
      <p>
        {translate(summary, {
          shown: models.length - kept.length,
          total: models.length,
        })}
      </p>
      {kept.length > 0 && (
        <ul>
          {kept.map((item) => (
            <li key={item.scene_id}>
              <Code>{item.scene_id}</Code>: {reasonText(item.reason)}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/**
 * What the Video says it needs to show, whether the registry answers it, and what waits.
 *
 * A requirement that waits always names its demand, so the owner can open the Demand Inbox and
 * fulfil it; nothing here is a dead end.
 */
export function StudioVisuals({ videoId }: { videoId: string }) {
  const resource = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/videos/{video_id}/visual-requirements", {
            params: { path: { video_id: videoId } },
          }),
        ),
      [videoId],
    ),
  );
  return (
    <Loaded resource={resource} what={translate("kebutuhan visual")}>
      {(data: VideoVisuals) => (
        <>
          <p>
            {translate("Revisi {revision}:", { revision: data.video_revision })}{" "}
            {missing(data) === 0 ? (
              <span className="badge good">{translate("Semua kebutuhan visual sudah ada")}</span>
            ) : (
              <span className="badge warn">
                {translate("{count} kebutuhan visual belum dibuat", { count: missing(data) })}
              </span>
            )}
          </p>
          {(data.scene_models ?? []).length > 0 && (
            <SceneModels
              models={data.scene_models ?? []}
              summary="{shown} dari {total} scene model tampil 3D di paket terakhir"
            />
          )}
          {(data.scene_moves ?? []).length > 0 && (
            <SceneModels
              models={data.scene_moves ?? []}
              summary="{shown} dari {total} scene bergerak mengikuti narasi di paket terakhir"
            />
          )}
          {data.requirements.length === 0 ? (
            <p className="empty">
              {translate("Video ini tidak menyebut kebutuhan visual. Sesi yang menulis naskah bisa menambahkan")}{" "}
              <Code>visual-requirements.json</Code>{" "}
              {translate("supaya kebutuhan tercatat sebelum paket dibuat.")}
            </p>
          ) : (
            <Paged items={data.requirements}>
              {(shown) => (
                <div className="scroll cards-sm" role="region" aria-label={translate("Kebutuhan visual")} tabIndex={0}>
                  <table className="w-full text-sm">
                    <caption className="visually-hidden">{translate("Kebutuhan visual Video ini")}</caption>
                    <thead>
                      <tr>
                        <th scope="col">{translate("Kebutuhan")}</th>
                        <th scope="col">{translate("Kategori")}</th>
                        <th scope="col">{translate("Scene")}</th>
                        <th scope="col">{translate("Keadaan")}</th>
                        <th scope="col">{translate("Alasan")}</th>
                        <th scope="col">{translate("Tindakan")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map((item) => (
                        <tr key={item.requirement_key}>
                          <td data-label={translate("Kebutuhan")}>
                            <div>
                            <Code>{item.requirement_key}</Code> {item.concept}
                            <p className="muted m-0">{translate("dari {source}", { source: item.source })}</p>
                            </div>
                          </td>
                          <td data-label={translate("Kategori")}>{item.category}</td>
                          <td data-label={translate("Scene")}>{item.scene_ids.join(", ") || "—"}</td>
                          <td data-label={translate("Keadaan")}>
                            <VaBadge
                              label={resolutionLabel(standing(item).resolution)}
                              tone={resolutionTone(standing(item).resolution)}
                            />
                          </td>
                          <td data-label={translate("Alasan")}>
                            <div>
                              {reasonText(standing(item).reason)}
                              {item.demand_reason && item.demand_state === "open" && !standing(item).undrawn && (
                                <p className="muted m-0">
                                  {translate("Model: {reason}", { reason: reasonText(item.demand_reason) })}
                                </p>
                              )}
                            </div>
                          </td>
                          <td data-label={translate("Tindakan")}>
                            {item.demand_id ? (
                              <a href={`#/visual-assets/demands/${item.demand_id}`}>{translate("Buka permintaan model")}</a>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Paged>
          )}
          {data.bindings.length > 0 && (
            <>
              <h3>{translate("Aset yang dibekukan untuk paket ini")}</h3>
              <ul className="va-grid">
                {data.bindings.map((binding, index) => {
                  const entry = binding as {
                    requirement_key?: string;
                    version_id?: string;
                    sha256?: string;
                    format?: string;
                  };
                  return (
                    <li key={`${entry.requirement_key}-${index}`} className="va-card">
                      <div className="va-card-body">
                        <strong>{entry.requirement_key}</strong>
                        <p className="muted m-0">
                          <Code>{entry.format?.toUpperCase()}</Code> ·{" "}
                          <Code>{String(entry.sha256 ?? "").slice(0, 16)}…</Code>
                        </p>
                        {entry.version_id && (
                          <a
                            href={`/api/v1/owner/visual-assets/versions/${entry.version_id}/content`}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {translate("Lihat berkas")}
                          </a>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {data.blocked.length > 0 && (
            <>
              <h3>{translate("Yang ditunggu paket ini")}</h3>
              <ul>
                {data.blocked.map((item, index) => {
                  const entry = item as { requirement_key?: string; reason?: string; demand_id?: string };
                  return (
                    <li key={`${entry.requirement_key}-${index}`}>
                      <Code>{entry.requirement_key}</Code>: {entry.reason}
                      {entry.demand_id && (
                        <>
                          {" · "}
                          <a href={`#/visual-assets/demands/${entry.demand_id}`}>{translate("penuhi permintaannya")}</a>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {resource.error && <Failure error={resource.error} onRetry={resource.reload} />}
        </>
      )}
    </Loaded>
  );
}
