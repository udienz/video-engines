import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { Code, Failure, Loaded, Panel, ReasonAction } from "../parts";
import { useAct } from "../useAct";
import { when } from "../format";
import {
  DEMAND_STATE_LABEL,
  RESOLUTION_LABEL,
  demandTone,
  incompatibilityText,
  resolutionTone,
  useOnce,
  versionContentUrl,
  versionTone,
  type CompatibleVersion,
  type Demand,
  type DemandDetail,
  type DemandPage,
} from "./api";
import { Facts, VaBadge } from "./parts";

/** One demand as a row: what it needs, who waits for it, and what happens next. */
function Row({ demand }: { demand: Demand }) {
  return (
    <tr>
      <td>
        <a href={`#/visual-assets/demands/${demand.id}`}>
          <strong>{demand.concept}</strong>
        </a>
        <p className="muted m-0">
          {demand.category} · proyeksi {demand.projection}
          {demand.style ? ` · gaya ${demand.style}` : ""}
        </p>
      </td>
      <td>
        <VaBadge label={DEMAND_STATE_LABEL[demand.state] ?? demand.state} tone={demandTone(demand.state)} />
      </td>
      <td>{demand.priority}</td>
      <td>
        {demand.videos} Video ({demand.required_videos} wajib)
      </td>
      <td>{demand.candidates}</td>
      <td>{demand.waiting_reason ?? "—"}</td>
      <td>{when(demand.updated_at)}</td>
    </tr>
  );
}

export function Demands() {
  const [query, set] = useHashQuery();
  const q = query.get("q") ?? "";
  const state = query.get("state") ?? "";
  const category = query.get("category") ?? "";
  const searchId = useId();
  const demands = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/demands", {
            params: {
              query: {
                q: q || undefined,
                state: (state || undefined) as "open" | undefined,
                category: category || undefined,
                limit: 50,
              },
            },
          }),
        ),
      [q, state, category],
    ),
  );
  return (
    <div className="grid gap-3">
      <Panel
        icon="info"
        title="Demand Inbox"
        note="Aset yang diminta oleh alur editorial. Memenuhinya melanjutkan Video yang menunggu."
      >
        <div className="va-row">
          <label htmlFor={searchId}>Cari</label>
          <Input
            id={searchId}
            value={q}
            placeholder="konsep, kategori, atau gaya"
            onChange={(event) => set({ q: event.target.value })}
          />
          <label htmlFor={`${searchId}-state`}>Keadaan</label>
          <select
            id={`${searchId}-state`}
            value={state}
            onChange={(event) => set({ state: event.target.value })}
          >
            <option value="">Semua</option>
            <option value="open">Terbuka</option>
            <option value="paused">Dijeda</option>
            <option value="satisfied">Terpenuhi</option>
            <option value="cancelled">Dibatalkan</option>
          </select>
          <label htmlFor={`${searchId}-category`}>Kategori</label>
          <Input
            id={`${searchId}-category`}
            value={category}
            placeholder="character, place, prop…"
            onChange={(event) => set({ category: event.target.value })}
          />
        </div>
        <Loaded resource={demands} what="permintaan aset">
          {(page: DemandPage) =>
            page.items.length === 0 ? (
              <p className="empty">
                Tidak ada permintaan yang cocok. Kalau semua Video sudah punya aset yang disetujui,
                daftar ini memang kosong.
              </p>
            ) : (
              <div className="scroll" role="region" aria-label="Daftar permintaan aset" tabIndex={0}>
                <table className="w-full text-sm">
                  <caption className="visually-hidden">
                    {page.total} permintaan aset, yang terbuka lebih dulu
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Kebutuhan</th>
                      <th scope="col">Keadaan</th>
                      <th scope="col">Prioritas</th>
                      <th scope="col">Video terkait</th>
                      <th scope="col">Kandidat</th>
                      <th scope="col">Menunggu</th>
                      <th scope="col">Diperbarui</th>
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((demand) => (
                      <Row key={demand.id} demand={demand} />
                    ))}
                  </tbody>
                </table>
              </div>
            )
          }
        </Loaded>
      </Panel>
    </div>
  );
}

/** The approved versions of this demand's category, each with the reason it cannot serve. */
function CompatibleList({
  demandId,
  onAttached,
}: {
  demandId: string;
  onAttached: () => void;
}) {
  const [picked, setPicked] = useState("");
  const [open, setOpen] = useState(false);
  const versions = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/demands/{demand_id}/compatible", {
            params: { path: { demand_id: demandId } },
          }),
        ),
      [demandId],
    ),
  );
  const { busy, error, run } = useAct(onAttached);
  const groupId = useId();
  if (!open) {
    return (
      <Button variant="outline" type="button" onClick={() => setOpen(true)}>
        Lampirkan aset yang sudah ada
      </Button>
    );
  }
  return (
    <div className="grid gap-3">
      {error && <Failure error={error} />}
      <Loaded resource={versions} what="aset yang cocok">
        {(rows: CompatibleVersion[]) =>
          rows.length === 0 ? (
            <p className="empty">
              Belum ada versi disetujui di kategori ini. Impor atau daftarkan asetnya dulu, lalu
              kembali ke sini.
            </p>
          ) : (
            <fieldset className="grid gap-2">
              <legend>Pilih satu versi</legend>
              {rows.map((row) => (
                <div key={row.version_id} className="va-row">
                  <input
                    type="radio"
                    id={`${groupId}-${row.version_id}`}
                    name={groupId}
                    value={row.version_id}
                    disabled={!row.compatible}
                    checked={picked === row.version_id}
                    onChange={() => setPicked(row.version_id)}
                  />
                  <label htmlFor={`${groupId}-${row.version_id}`}>
                    {row.asset_name} · versi {row.version} · <Code>{row.format.toUpperCase()}</Code>
                  </label>
                  <VaBadge
                    label={row.compatible ? "Cocok" : incompatibilityText(row.reason)}
                    tone={row.compatible ? "good" : "warn"}
                  />
                  <a href={versionContentUrl(row.version_id)} target="_blank" rel="noreferrer">
                    Lihat berkas
                  </a>
                </div>
              ))}
            </fieldset>
          )
        }
      </Loaded>
      <div className="actions">
        <Button
          type="button"
          disabled={!picked || busy}
          onClick={() =>
            run(() =>
              unwrap(
                api.POST("/v1/owner/visual-assets/demands/{demand_id}/satisfy", {
                  params: { path: { demand_id: demandId } },
                  body: { version_id: picked },
                }),
              ),
            )
          }
        >
          Pakai versi ini
        </Button>
        <Button variant="outline" type="button" onClick={() => setOpen(false)}>
          Tutup
        </Button>
      </div>
    </div>
  );
}

/** One candidate: what it is, where to see it, and the decision buttons. */
function Candidate({
  candidate,
  changed,
}: {
  candidate: DemandDetail["candidate_rows"][number];
  changed: () => void;
}) {
  const decision = (status: "approved" | "rejected" | "quarantined") => (reason: string) =>
    unwrap(
      api.POST("/v1/owner/visual-assets/demands/candidates/{candidate_id}/decision", {
        params: { path: { candidate_id: candidate.id } },
        body: { decision: status, reason },
      }),
    );
  return (
    <div className="va-card-body">
      <div className="va-row">
        <strong>{candidate.asset_slug ?? candidate.asset_id}</strong>
        <span className="muted">
          versi {candidate.version ?? "?"} · diusulkan {when(candidate.created_at)}
        </span>
        <VaBadge label={candidate.status} tone={versionTone(candidate.status)} />
        <a href={versionContentUrl(candidate.version_id)} target="_blank" rel="noreferrer">
          Lihat berkas
        </a>
      </div>
      {candidate.note && <p className="muted m-0">{candidate.note}</p>}
      {candidate.status === "proposed" && (
        <div className="actions">
          <ReasonAction
            label="Setujui"
            subject={candidate.asset_slug ?? candidate.version_id}
            required
            run={decision("approved")}
            done={changed}
          />
          <ReasonAction
            label="Tolak"
            subject={candidate.asset_slug ?? candidate.version_id}
            required
            run={decision("rejected")}
            done={changed}
          />
          <ReasonAction
            label="Karantina"
            subject={candidate.asset_slug ?? candidate.version_id}
            required
            run={decision("quarantined")}
            done={changed}
          />
        </div>
      )}
      {candidate.status !== "proposed" && candidate.decided_by && (
        <p className="muted m-0">
          Diputuskan {when(candidate.decided_at ?? undefined)} oleh <Code>{candidate.decided_by}</Code>
        </p>
      )}
    </div>
  );
}

export function DemandPage({ demandId }: { demandId: string }) {
  const demand = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/demands/{demand_id}", {
            params: { path: { demand_id: demandId } },
          }),
        ),
      [demandId],
    ),
  );
  const { busy, error, run, reload } = useAct(demand.reload);
  const [priority, setPriority] = useState("");
  return (
    <Loaded resource={demand} what="permintaan aset">
      {(detail: DemandDetail) => (
        <div className="grid gap-3">
          <Panel
            icon="info"
            title={detail.concept}
            note={`${detail.category} · ${DEMAND_STATE_LABEL[detail.state] ?? detail.state} · ${detail.next_action}`}
            link={{ href: "#/visual-assets/demands", label: "Kembali ke Demand Inbox" }}
          >
            <div className="va-row">
              <VaBadge
                label={DEMAND_STATE_LABEL[detail.state] ?? detail.state}
                tone={demandTone(detail.state)}
              />
              <span className="muted">prioritas {detail.priority}</span>
              {detail.waiting_reason && <span className="muted">menunggu: {detail.waiting_reason}</span>}
            </div>
            <Facts
              rows={[
                ["Proyeksi", detail.projection],
                ["Gaya", detail.style ?? "apa saja"],
                ["Fitur", detail.features.length ? detail.features.join(", ") : "tidak diminta"],
                ["Aksi", detail.actions.length ? detail.actions.join(", ") : "tidak diminta"],
                ["Fakta", detail.factuality],
                [
                  "Format",
                  detail.preferred_formats.length
                    ? detail.preferred_formats.map((value) => value.toUpperCase()).join(", ")
                    : "apa saja",
                ],
                ["Dibuat", when(detail.created_at)],
                ["Diperbarui", when(detail.updated_at)],
              ]}
            />
            {error && <Failure error={error} />}
            <div className="actions">
              <Button
                variant="outline"
                type="button"
                onClick={() =>
                  window.open(`/api/v1/owner/visual-assets/demands/${detail.id}/manifest`, "_blank")
                }
              >
                Ekspor manifes
              </Button>
              {detail.state === "open" || detail.state === "paused" ? (
                <CompatibleList demandId={detail.id} onAttached={reload} />
              ) : null}
              <a href="#/visual-assets/import">Impor aset baru</a>
              {detail.state === "open" && (
                <ReasonAction
                  label="Jeda"
                  subject={detail.concept}
                  required
                  run={(reason) =>
                    unwrap(
                      api.POST("/v1/owner/visual-assets/demands/{demand_id}/pause", {
                        params: { path: { demand_id: detail.id } },
                        body: { reason },
                      }),
                    )
                  }
                  done={reload}
                />
              )}
              {(detail.state === "paused" || detail.state === "cancelled") && (
                <ReasonAction
                  label="Buka lagi"
                  subject={detail.concept}
                  required
                  run={(reason) =>
                    unwrap(
                      api.POST("/v1/owner/visual-assets/demands/{demand_id}/reopen", {
                        params: { path: { demand_id: detail.id } },
                        body: { reason },
                      }),
                    )
                  }
                  done={reload}
                />
              )}
              {(detail.state === "open" || detail.state === "paused") && (
                <ReasonAction
                  label="Batalkan"
                  subject={detail.concept}
                  required
                  run={(reason) =>
                    unwrap(
                      api.POST("/v1/owner/visual-assets/demands/{demand_id}/cancel", {
                        params: { path: { demand_id: detail.id } },
                        body: { reason },
                      }),
                    )
                  }
                  done={reload}
                />
              )}
            </div>
            <div className="va-row">
              <label htmlFor={`${demandId}-priority`}>Prioritas</label>
              <Input
                id={`${demandId}-priority`}
                value={priority}
                inputMode="numeric"
                placeholder={String(detail.priority)}
                onChange={(event) => setPriority(event.target.value)}
              />
              <Button
                variant="outline"
                type="button"
                disabled={busy || !priority}
                onClick={() =>
                  run(() =>
                    unwrap(
                      api.POST("/v1/owner/visual-assets/demands/{demand_id}/priority", {
                        params: {
                          path: { demand_id: detail.id },
                          query: { priority: Number(priority) },
                        },
                      }),
                    ),
                  )
                }
              >
                Simpan prioritas
              </Button>
            </div>
          </Panel>

          <Panel icon="git" title="Video yang menunggu" note="Setiap baris satu kebutuhan di satu revisi.">
            {detail.links.length === 0 ? (
              <p className="empty">Tidak ada Video yang menunggu aset ini.</p>
            ) : (
              <div className="scroll" role="region" aria-label="Video yang menunggu" tabIndex={0}>
                <table className="w-full text-sm">
                  <caption className="visually-hidden">Video, revisi, dan scene yang menunggu</caption>
                  <thead>
                    <tr>
                      <th scope="col">Video</th>
                      <th scope="col">Revisi</th>
                      <th scope="col">Kebutuhan</th>
                      <th scope="col">Scene</th>
                      <th scope="col">Wajib</th>
                      <th scope="col">Keadaan</th>
                      <th scope="col">Alasan</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.links.map((link) => (
                      <tr key={`${link.video_id}-${link.requirement_key}`}>
                        <td>{link.video_id}</td>
                        <td>{link.video_revision}</td>
                        <td>
                          <Code>{link.requirement_key}</Code>
                        </td>
                        <td>{link.scene_ids.join(", ") || "—"}</td>
                        <td>{link.required ? "ya" : "opsional"}</td>
                        <td>
                          <VaBadge
                            label={RESOLUTION_LABEL[link.resolution] ?? link.resolution}
                            tone={resolutionTone(link.resolution)}
                          />
                        </td>
                        <td>{link.resolution_reason ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel
            icon="shield"
            title="Kandidat"
            note="Aset yang diusulkan untuk memenuhi permintaan ini. Menyetujui salah satunya melanjutkan Video."
          >
            {detail.candidate_rows.length === 0 ? (
              <p className="empty">
                Belum ada kandidat. Lampirkan versi yang sudah disetujui, atau impor aset baru lebih
                dulu.
              </p>
            ) : (
              <ul className="va-grid">
                {detail.candidate_rows.map((candidate) => (
                  <li key={candidate.id} className="va-card">
                    <Candidate candidate={candidate} changed={reload} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </Loaded>
  );
}
