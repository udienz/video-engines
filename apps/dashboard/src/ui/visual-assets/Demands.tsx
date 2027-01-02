import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { SortHead, ViewOptions } from "../tableView";
import { useView, useWhenReady, type View } from "../useView";
import { translate } from "../i18n";
import { Code, Failure, Loaded, Panel, ReasonAction } from "../parts";
import { useAct } from "../useAct";
import { when } from "../format";
import { Paged } from "../Paged";
import { PageNav } from "../PageNav";
import {
  demandStateLabel,
  demandTone,
  incompatibilityText,
  reasonText,
  resolutionLabel,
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
/** key, header, the server's sort name */
const COLUMNS = [
  ["need", "Kebutuhan", "concept"],
  ["state", "Keadaan", "state"],
  ["priority", "Prioritas", "priority"],
  ["videos", "Video terkait", "videos"],
  ["candidates", "Kandidat", "candidates"],
  ["waiting", "Menunggu", undefined],
  ["updated", "Diperbarui", "updated"],
] as const;
const SORTS = ["concept", "state", "priority", "videos", "candidates", "updated"] as const;

function Row({ demand, hidden }: { demand: Demand; hidden: View["hidden"] }) {
  return (
    <tr>
      <td>
        <a href={`#/visual-assets/demands/${demand.id}`}>
          <strong>{demand.concept}</strong>
        </a>
        <p className="muted m-0">
          {translate("{category} · proyeksi {projection}", {
            category: demand.category,
            projection: demand.projection,
          })}
          {demand.style ? translate(" · gaya {style}", { style: demand.style }) : ""}
        </p>
      </td>
      {!hidden.has("state") && (
        <td>
          <VaBadge label={demandStateLabel(demand.state)} tone={demandTone(demand.state)} />
        </td>
      )}
      {!hidden.has("priority") && <td>{demand.priority}</td>}
      {!hidden.has("videos") && (
        <td>
          {translate("{videos} Video ({required} wajib)", {
            videos: demand.videos,
            required: demand.required_videos,
          })}
        </td>
      )}
      {!hidden.has("candidates") && <td>{demand.candidates}</td>}
      {!hidden.has("waiting") && <td>{reasonText(demand.waiting_reason)}</td>}
      {!hidden.has("updated") && <td>{when(demand.updated_at)}</td>}
    </tr>
  );
}

const PAGE_SIZE = 50;

export function Demands() {
  const [query, set] = useHashQuery();
  const q = query.get("q") ?? "";
  const view = useView("demands", { filters: ["state", "category"], pageSize: PAGE_SIZE, sorts: [...SORTS] });
  const { state, category } = view.filters;
  const sort = SORTS.find((value) => value === view.sort);
  const { order, pageSize = PAGE_SIZE } = view;
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const searchId = useId();
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    set({ q: text("q"), page: undefined });
    // Searching alone does not turn a linked filter into a remembered one.
    if (text("category") !== category) view.setFilters({ category: text("category") });
  };
  const load = useCallback(
    () =>
      unwrap(
        api.GET("/v1/owner/visual-assets/demands", {
          params: {
            query: {
              q: q || undefined,
              state: (state || undefined) as "open" | undefined,
              category: category || undefined,
              limit: pageSize,
              page,
              sort,
              order,
            },
          },
        }),
      ),
    [q, state, category, page, pageSize, sort, order],
  );
  const demands = useOnce(useWhenReady(view.ready, load));
  return (
    <div className="grid gap-3">
      <Panel
        icon="info"
        title="Demand Inbox"
        note={translate("Aset yang diminta oleh alur editorial. Memenuhinya melanjutkan Video yang menunggu.")}
      >
        <form className="filter" role="search" onSubmit={search}>
          <label htmlFor={searchId}>{translate("Cari")}</label>
          {/* Keyed by the address, so a back navigation shows the text that is being searched. */}
          <Input
            key={`q-${q}`}
            id={searchId}
            name="q"
            type="search"
            defaultValue={q}
            maxLength={200}
            placeholder={translate("konsep, kategori, atau gaya")}
          />
          <label htmlFor={`${searchId}-category`}>{translate("Kategori")}</label>
          <Input
            key={`category-${category}`}
            id={`${searchId}-category`}
            name="category"
            defaultValue={category}
            maxLength={64}
            placeholder="character, place, prop…"
          />
          <Button type="submit" variant="outline">
            {translate("Cari")}
          </Button>
          <label htmlFor={`${searchId}-state`}>{translate("Keadaan")}</label>
          <NativeSelect
            id={`${searchId}-state`}
            value={state}
            onChange={(event) => view.setFilters({ state: event.target.value })}
          >
            <option value="">{translate("Semua")}</option>
            <option value="open">{translate("Terbuka")}</option>
            <option value="paused">{translate("Dijeda")}</option>
            <option value="satisfied">{translate("Terpenuhi")}</option>
            <option value="cancelled">{translate("Dibatalkan")}</option>
          </NativeSelect>
        </form>
        <ViewOptions view={view} columns={COLUMNS.slice(1).map(([key, label]) => [key, translate(label)])} />
        <Loaded resource={demands} what={translate("permintaan aset")}>
          {(result: DemandPage) =>
            result.items.length === 0 && result.total > 0 ? (
              <>
                <p className="empty">{translate("Halaman ini kosong. Daftarnya lebih pendek dari itu.")}</p>
                <PageNav page={page} pages={Math.ceil(result.total / pageSize)} onChange={(n) => set({ page: String(n) })} />
              </>
            ) : result.items.length === 0 ? (
              <p className="empty">
                {translate(
                  "Tidak ada permintaan yang cocok. Kalau semua Video sudah punya aset yang disetujui, daftar ini memang kosong.",
                )}
              </p>
            ) : (
              <>
              <div
                className="scroll"
                role="region"
                aria-label={translate("Daftar permintaan aset")}
                tabIndex={0}
              >
                <table className="w-full text-sm">
                  <caption className="visually-hidden">
                    {translate("{total} permintaan aset, yang terbuka lebih dulu", { total: result.total })}
                  </caption>
                  <thead>
                    <tr>
                      {COLUMNS.filter(([key]) => !view.hidden.has(key)).map(([key, label, by]) => (
                        <SortHead key={key} view={view} sort={by} label={translate(label)} />
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.items.map((demand) => (
                      <Row key={demand.id} demand={demand} hidden={view.hidden} />
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="pager-bar">
                <p>
                  {translate("Menampilkan {from}–{to} dari {total} permintaan", {
                    from: (page - 1) * pageSize + 1,
                    to: (page - 1) * pageSize + result.items.length,
                    total: result.total,
                  })}
                </p>
                <PageNav page={page} pages={Math.ceil(result.total / pageSize)} onChange={(n) => set({ page: String(n) })} />
              </div>
              </>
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
        {translate("Lampirkan aset yang sudah ada")}
      </Button>
    );
  }
  return (
    <div className="grid gap-3">
      {error && <Failure error={error} />}
      <Loaded resource={versions} what={translate("aset yang cocok")}>
        {(rows: CompatibleVersion[]) =>
          rows.length === 0 ? (
            <p className="empty">
              {translate(
                "Belum ada versi disetujui di kategori ini. Impor atau daftarkan asetnya dulu, lalu kembali ke sini.",
              )}
            </p>
          ) : (
            <div className="grid gap-2">
              <label htmlFor={`${groupId}-version`}>{translate("Pilih satu versi")}</label>
              {/* A searchable list: the library has far more assets than fit on a page. */}
              <NativeSelect
                id={`${groupId}-version`}
                value={picked}
                onChange={(event) => setPicked(event.target.value)}
              >
                <option value="">{translate("Pilih aset…")}</option>
                {[...rows]
                  .sort((a, b) => Number(b.compatible) - Number(a.compatible))
                  .map((row) => (
                    <option key={row.version_id} value={row.version_id} disabled={!row.compatible}>
                      {translate("{asset} · versi {version} · {format}", {
                        asset: row.asset_name,
                        version: row.version,
                        format: row.format.toUpperCase(),
                      })}
                      {row.compatible ? "" : ` · ${incompatibilityText(row.reason)}`}
                    </option>
                  ))}
              </NativeSelect>
              {picked && (
                <a href={versionContentUrl(picked)} target="_blank" rel="noreferrer">
                  {translate("Lihat berkas")}
                </a>
              )}
            </div>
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
          {translate("Pakai versi ini")}
        </Button>
        <Button variant="outline" type="button" onClick={() => setOpen(false)}>
          {translate("Tutup")}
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
        body: { decision: status, reason: reason || translate("Diputuskan pemilik") },
      }),
    );
  const { busy, error, run } = useAct(changed);
  return (
    <div className="va-card-body">
      <div className="va-row">
        <strong>{candidate.asset_slug ?? candidate.asset_id}</strong>
        <span className="muted">
          {translate("versi {version} · diusulkan {when}", {
            version: candidate.version ?? "?",
            when: when(candidate.created_at),
          })}
        </span>
        <VaBadge label={candidate.status} tone={versionTone(candidate.status)} />
        <a href={versionContentUrl(candidate.version_id)} target="_blank" rel="noreferrer">
          {translate("Lihat berkas")}
        </a>
      </div>
      {candidate.note && <p className="muted m-0">{candidate.note}</p>}
      {candidate.status === "proposed" && (
        <div className="actions">
          <Button
            variant="outline"
            type="button"
            disabled={busy}
            aria-label={`${translate("Setujui")} ${candidate.asset_slug ?? candidate.version_id}`}
            onClick={() => void run(() => decision("approved")(""))}
          >
            {translate("Setujui")}
          </Button>
          <ReasonAction
            label={translate("Tolak")}
            subject={candidate.asset_slug ?? candidate.version_id}
            required={false}
            run={decision("rejected")}
            done={changed}
          />
          <ReasonAction
            label={translate("Karantina")}
            subject={candidate.asset_slug ?? candidate.version_id}
            required={false}
            run={decision("quarantined")}
            done={changed}
          />
        {error && <Failure error={error} onRetry={changed} />}
        </div>
      )}
      {candidate.status !== "proposed" && candidate.decided_by && (
        <p className="muted m-0">
          {translate("Diputuskan {when} oleh", { when: when(candidate.decided_at ?? undefined) })}{" "}
          <Code>{candidate.decided_by}</Code>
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
    <Loaded resource={demand} what={translate("permintaan aset")}>
      {(detail: DemandDetail) => (
        <div className="grid gap-3">
          <Panel
            icon="info"
            title={detail.concept}
            note={translate("{category} · {state} · {next}", {
              category: detail.category,
              state: demandStateLabel(detail.state),
              next: detail.next_action,
            })}
            link={{ href: "#/visual-assets/demands", label: translate("Kembali ke Demand Inbox") }}
          >
            <div className="va-row">
              <VaBadge label={demandStateLabel(detail.state)} tone={demandTone(detail.state)} />
              <span className="muted">
                {translate("prioritas {priority}", { priority: detail.priority })}
              </span>
              {detail.waiting_reason && (
                <span className="muted">
                  {translate("menunggu: {reason}", { reason: reasonText(detail.waiting_reason) })}
                </span>
              )}
            </div>
            <Facts
              rows={[
                [translate("Proyeksi"), detail.projection],
                [translate("Gaya"), detail.style ?? translate("apa saja")],
                [
                  translate("Fitur"),
                  detail.features.length ? detail.features.join(", ") : translate("tidak diminta"),
                ],
                [
                  translate("Aksi"),
                  detail.actions.length ? detail.actions.join(", ") : translate("tidak diminta"),
                ],
                [translate("Fakta"), detail.factuality],
                [
                  translate("Format"),
                  detail.preferred_formats.length
                    ? detail.preferred_formats.map((value) => value.toUpperCase()).join(", ")
                    : translate("apa saja"),
                ],
                [translate("Dibuat"), when(detail.created_at)],
                [translate("Diperbarui"), when(detail.updated_at)],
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
                {translate("Ekspor manifes")}
              </Button>
              {detail.state === "open" || detail.state === "paused" ? (
                <CompatibleList demandId={detail.id} onAttached={reload} />
              ) : null}
              <a href="#/visual-assets/import">{translate("Impor aset baru")}</a>
              {detail.can_retry && (
                <Button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void run(() =>
                      unwrap(
                        api.POST("/v1/owner/visual-assets/demands/{demand_id}/reopen", {
                          params: { path: { demand_id: detail.id } },
                          body: { reason: "search again" },
                        }),
                      ),
                    )
                  }
                >
                  {translate("Cari atau buat lagi")}
                </Button>
              )}
              {detail.state === "open" && (
                <ReasonAction
                  label={translate("Jeda")}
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
                  label={translate("Buka lagi")}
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
                  label={translate("Batalkan")}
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
              <label htmlFor={`${demandId}-priority`}>{translate("Prioritas")}</label>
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
                {translate("Simpan prioritas")}
              </Button>
            </div>
          </Panel>

          <Panel
            icon="git"
            title={translate("Video yang menunggu")}
            note={translate("Setiap baris satu kebutuhan di satu revisi.")}
          >
            {detail.links.length === 0 ? (
              <p className="empty">{translate("Tidak ada Video yang menunggu aset ini.")}</p>
            ) : (
              <Paged items={detail.links}>
                {(shown) => (
                  <div
                    className="scroll"
                    role="region"
                    aria-label={translate("Video yang menunggu")}
                    tabIndex={0}
                  >
                    <table className="w-full text-sm">
                      <caption className="visually-hidden">
                        {translate("Video, revisi, dan scene yang menunggu")}
                      </caption>
                      <thead>
                        <tr>
                          <th scope="col">{translate("Video")}</th>
                          <th scope="col">{translate("Revisi")}</th>
                          <th scope="col">{translate("Kebutuhan")}</th>
                          <th scope="col">{translate("Scene")}</th>
                          <th scope="col">{translate("Wajib")}</th>
                          <th scope="col">{translate("Keadaan")}</th>
                          <th scope="col">{translate("Alasan")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {shown.map((link) => (
                          <tr key={`${link.video_id}-${link.requirement_key}`}>
                            <td>{link.video_id}</td>
                            <td>{link.video_revision}</td>
                            <td>
                              <Code>{link.requirement_key}</Code>
                            </td>
                            <td>{link.scene_ids.join(", ") || "—"}</td>
                            <td>{link.required ? translate("ya") : translate("opsional")}</td>
                            <td>
                              <VaBadge
                                label={resolutionLabel(link.resolution)}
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
              </Paged>
            )}
          </Panel>

          <Panel
            icon="shield"
            title={translate("Kandidat")}
            note={translate(
              "Aset yang diusulkan untuk memenuhi permintaan ini. Menyetujui salah satunya melanjutkan Video.",
            )}
          >
            {detail.candidate_rows.length === 0 ? (
              <p className="empty">
                {translate(
                  "Belum ada kandidat. Lampirkan versi yang sudah disetujui, atau impor aset baru lebih dulu.",
                )}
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
