import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { Code, Failure, Loaded } from "../parts";
import {
  RESOLUTION_LABEL,
  resolutionTone,
  type VideoVisuals,
} from "../visual-assets/api";
import { VaBadge } from "../visual-assets/parts";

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
    <Loaded resource={resource} what="kebutuhan visual">
      {(data: VideoVisuals) => (
        <>
          <p>
            Revisi {data.video_revision}:{" "}
            {data.ready ? (
              <span className="badge good">Semua kebutuhan wajib tersedia</span>
            ) : (
              <span className="badge warn">
                {data.blocked.length} kebutuhan wajib masih menunggu aset
              </span>
            )}
          </p>
          {data.requirements.length === 0 ? (
            <p className="empty">
              Video ini tidak menyebut kebutuhan visual. Sesi yang menulis naskah bisa menambahkan{" "}
              <Code>visual-requirements.json</Code> supaya kebutuhan tercatat sebelum paket dibuat.
            </p>
          ) : (
            <div className="scroll" role="region" aria-label="Kebutuhan visual" tabIndex={0}>
              <table className="w-full text-sm">
                <caption className="visually-hidden">Kebutuhan visual Video ini</caption>
                <thead>
                  <tr>
                    <th scope="col">Kebutuhan</th>
                    <th scope="col">Kategori</th>
                    <th scope="col">Scene</th>
                    <th scope="col">Wajib</th>
                    <th scope="col">Keadaan</th>
                    <th scope="col">Alasan</th>
                    <th scope="col">Tindakan</th>
                  </tr>
                </thead>
                <tbody>
                  {data.requirements.map((item) => (
                    <tr key={item.requirement_key}>
                      <td>
                        <Code>{item.requirement_key}</Code> {item.concept}
                        <p className="muted m-0">dari {item.source}</p>
                      </td>
                      <td>{item.category}</td>
                      <td>{item.scene_ids.join(", ") || "—"}</td>
                      <td>{item.required ? "ya" : "opsional"}</td>
                      <td>
                        <VaBadge
                          label={RESOLUTION_LABEL[item.resolution] ?? item.resolution}
                          tone={resolutionTone(item.resolution)}
                        />
                      </td>
                      <td>{item.resolution_reason ?? "—"}</td>
                      <td>
                        {item.demand_id ? (
                          <a href={`#/visual-assets/demands/${item.demand_id}`}>Buka permintaan aset</a>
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
          {data.bindings.length > 0 && (
            <>
              <h3>Aset yang dibekukan untuk paket ini</h3>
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
                            Lihat berkas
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
              <h3>Yang ditunggu paket ini</h3>
              <ul>
                {data.blocked.map((item, index) => {
                  const entry = item as { requirement_key?: string; reason?: string; demand_id?: string };
                  return (
                    <li key={`${entry.requirement_key}-${index}`}>
                      <Code>{entry.requirement_key}</Code>: {entry.reason}
                      {entry.demand_id && (
                        <>
                          {" · "}
                          <a href={`#/visual-assets/demands/${entry.demand_id}`}>penuhi permintaannya</a>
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
