import { useCallback, useId, useState, type FormEvent, type MouseEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { TableBody, TableCell, TableHeader, TableRow } from "@/components/ui/table";
import { ApiError, api, unwrap, type Schemas } from "../../api/client";
import { DataTable } from "../DataTable";
import { recent } from "../format";
import { HashTabs, useHashTab } from "../HashTabs";
import { useHashQuery, useResource, type Resource } from "../hooks";
import { translate } from "../i18n";
import { EDITORIAL_STATUSES, editorialLabel, editorialTone } from "../labels";
import { PagerBar } from "../Paged";
import { holdText } from "../nextStep";
import { Code, Failure, Loaded, ReasonAction } from "../parts";
import { MODE_KEYS, gateLabel, kindLabel, modeLabel } from "../studioLabels";
import { StageBadge, StageList } from "../StageProgress";
import { SortHead, sortChoices, ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { StudioCosts } from "./StudioCosts";
import { StudioProduction } from "./StudioProduction";

const PAGE_SIZE = 25;
/** key, header, the server's sort name */
const COLUMNS = [
  ["video", "Video", "title"],
  ["mode", "Mode", "mode"],
  ["status", "Status", "status"],
  ["step", "Langkah berjalan", undefined],
  ["updated", "Diperbarui", "updated"],
] as const;
const SORTS = ["title", "mode", "status", "updated"] as const;

/** The longest list of held tasks the server sends at once. */
const HELD_LIMIT = 200;
const TABS = [
  { key: "video", label: "Video" },
  { key: "tertahan", label: "Tertahan" },
  { key: "produksi", label: "Produksi" },
  { key: "biaya", label: "Biaya" },
] as const;

const openRow = (href: string) => (event: MouseEvent<HTMLElement>) => {
  if ((event.target as HTMLElement).closest("a, button")) return;
  window.location.hash = href;
};

export function StudioList() {
  const open = useHashTab(TABS, TABS[0]).key;
  const held = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/held-tasks", { params: { query: { without_video: true, page_size: HELD_LIMIT } } })),
      [],
    ),
  );
  const waiting = held.data?.total ?? 0;
  return (
    <div className="grid gap-3">
      <div className="actions">
        <Button asChild>
          <a href="#/studio/baru">{translate("Buat Video")}</a>
        </Button>
      </div>
      <HashTabs
        label={translate("Isi Studio")}
        open={open}
        tabs={TABS.map(({ key, label }) => ({ key, label: translate(label), count: key === "tertahan" ? held.data?.total : undefined }))}
      >
        {open === "video" && (
          <>
            {waiting > 0 && (
              <p className="text-warn font-bold" role="status">
                {translate("{count} task tertahan sebelum menjadi Video.", { count: waiting })}{" "}
                <a href="#/studio?tab=tertahan">{translate("Lihat yang tertahan")}</a>
              </p>
            )}
            <WritingRequests />
            <VideoList />
          </>
        )}
        {open === "tertahan" && <HeldTasks tasks={held} />}
        {open === "produksi" && <StudioProduction />}
        {open === "biaya" && <StudioCosts />}
      </HashTabs>
    </div>
  );
}

function VideoList() {
  const [query, setQuery] = useHashQuery();
  const view = useView("studio_videos", { filters: ["status", "mode"], pageSize: PAGE_SIZE, sorts: [...SORTS] });
  const status = EDITORIAL_STATUSES.find((value) => value === view.filters.status) ?? "";
  const mode = MODE_KEYS.find((value) => value === view.filters.mode) ?? "";
  const sort = SORTS.find((value) => value === view.sort);
  const { order, pageSize = PAGE_SIZE } = view;
  // The server's own order, shown on its header until the account chooses one.
  const headers = { ...view, sort: sort ?? "updated", order: sort ? order : ("desc" as const) };
  const shown = COLUMNS.filter(([key]) => !view.hidden.has(key));
  const q = query.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const ids = [useId(), useId()];

  const load = useCallback(
    () =>
      unwrap(
        api.GET("/v1/owner/studio/videos", {
          params: {
            query: { status: status || undefined, mode: mode || undefined, q: q || undefined, page, page_size: pageSize, sort, order },
          },
        }),
      ),
    [status, mode, q, page, pageSize, sort, order],
  );
  const list = useResource(useWhenReady(view.ready, load));
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [failures, setFailures] = useState<ApiError[]>([]);

  const waitingRows = list.data?.items.filter((row) => row.progress?.state === "waiting_owner") ?? [];
  const selectedWaiting = waitingRows.filter((row) => selected.has(row.video_id));
  const [confirmingReject, setConfirmingReject] = useState(false);
  const toggleAll = () =>
    setSelected((current) =>
      waitingRows.every((row) => current.has(row.video_id))
        ? new Set([...current].filter((id) => !waitingRows.some((row) => row.video_id === id)))
        : new Set([...current, ...waitingRows.map((row) => row.video_id)]),
    );
  const rejectSelected = async () => {
    const failed: ApiError[] = [];
    for (const row of selectedWaiting) {
      try {
        await unwrap(
          api.POST("/v1/owner/studio/videos/{video_id}/abandon", {
            params: { path: { video_id: row.video_id } },
          }),
        );
      } catch (error) {
        failed.push(error instanceof ApiError ? error : new ApiError(0, "network.error", String(error)));
      }
    }
    setFailures(failed);
    setSelected(new Set());
    await list.reload();
  };

  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = new FormData(event.currentTarget).get("q");
    setQuery({ q: typeof text === "string" ? text.trim() : "", page: undefined });
  };

  return (
    <section aria-labelledby="studio-list-h">
      <h2 id="studio-list-h">{translate("Daftar Video")}</h2>
      <form onSubmit={search} role="search" className="mb-3 flex gap-2">
        <Input
          name="q"
          type="search"
          defaultValue={q}
          key={q}
          maxLength={100}
          aria-label={translate("Cari di {name}", { name: translate("Daftar Video") })}
          placeholder={translate("Judul atau ID")}
        />
        <Button type="submit" variant="outline">
          {translate("Cari")}
        </Button>
      </form>
      <div className="filter">
        <div className="flex items-center gap-2">
          <label htmlFor={ids[0]}>{translate("Status")}</label>
          <NativeSelect id={ids[0]} value={status} onChange={(e) => view.setFilters({ status: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            {EDITORIAL_STATUSES.map((value) => (
              <option key={value} value={value}>
                {editorialLabel(value)}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor={ids[1]}>{translate("Mode")}</label>
          <NativeSelect id={ids[1]} value={mode} onChange={(e) => view.setFilters({ mode: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            {MODE_KEYS.map((value) => (
              <option key={value} value={value}>
                {modeLabel(value)}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      <ViewOptions
        view={view}
        sorts={sortChoices(COLUMNS.flatMap(([, label, by]) => (by ? [{ key: by, label: translate(label), time: by === "updated" }] : [])))}
        columns={COLUMNS.slice(1).map(([key, label]) => [key, translate(label)])}
      />
      {failures.map((error, index) => <Failure key={`${index}-${error.message}`} error={error} />)}
      <Loaded resource={list} what={translate("daftar Video")}>
        {(data) =>
          data.items.length === 0 ? (
            <p className="empty">
              {status || mode || q
                ? translate("Tidak ada Video yang cocok dengan filter ini.")
                : translate("Belum ada Video. Buat yang pertama.")}
            </p>
          ) : (
            <>
              {waitingRows.length > 0 && (
                <div className="mb-3">
                  <Button type="button" variant="outline" onClick={toggleAll}>
                    {translate("Pilih semua yang menunggu")}
                  </Button>
                  {selectedWaiting.length > 0 && (
                    <>
                      <Button type="button" variant="destructive" onClick={() => setConfirmingReject(true)}>
                        {translate("Tolak {count} Video terpilih", { count: selectedWaiting.length })}
                      </Button>
                      {confirmingReject && (
                        <div role="group" aria-label={translate("Tolak penerbitan {count} Video? Tidak ada yang diterbitkan dan tidak ada data yang dihapus.", { count: selectedWaiting.length })}>
                          <p>{translate("Tolak penerbitan {count} Video? Tidak ada yang diterbitkan dan tidak ada data yang dihapus.", { count: selectedWaiting.length })}</p>
                          <Button type="button" variant="destructive" onClick={() => { setConfirmingReject(false); void rejectSelected(); }}>
                            {translate("Tolak")}
                          </Button>
                          <Button type="button" variant="outline" onClick={() => setConfirmingReject(false)}>
                            {translate("Batal")}
                          </Button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}
              <div className="scroll cards-sm" role="region" aria-label={translate("Daftar Video Studio")} tabIndex={0}>
                <table className="w-full text-sm">
                  <caption className="visually-hidden">{translate("Video Studio")}</caption>
                  <TableHeader>
                    <TableRow>
                      {waitingRows.length > 0 && <th scope="col"><span className="visually-hidden">{translate("Pilih")}</span></th>}
                      {shown.map(([key, label, by]) => (
                        <SortHead key={key} view={headers} sort={by} label={translate(label)} />
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.items.map((row) => {
                      const href = `#/studio/${encodeURIComponent(row.video_id)}`;
                      return (
                        <TableRow key={row.video_id} onClick={openRow(href)} className="cursor-pointer">
                          {waitingRows.length > 0 && (
                            <TableCell data-label={translate("Pilih")}>
                              {row.progress?.state === "waiting_owner" && (
                                <input
                                  type="checkbox"
                                  aria-label={translate("Pilih {title}", { title: row.title })}
                                  checked={selected.has(row.video_id)}
                                  onChange={() =>
                                    setSelected((current) => {
                                      const next = new Set(current);
                                      if (next.has(row.video_id)) next.delete(row.video_id);
                                      else next.add(row.video_id);
                                      return next;
                                    })
                                  }
                                  onClick={(event) => event.stopPropagation()}
                                />
                              )}
                            </TableCell>
                          )}
                          <TableCell data-label={translate("Video")}>
                            <a href={href}>{row.title}</a>
                            <small className="block muted" translate="no">
                              {row.video_id}
                            </small>
                          </TableCell>
                          {!view.hidden.has("mode") && <TableCell data-label={translate("Mode")}>{modeLabel(row.mode)}</TableCell>}
                          {!view.hidden.has("status") && <TableCell data-label={translate("Status")}>
                            <span className={`badge ${editorialTone(row.editorial_status)}`}>
                              {editorialLabel(row.editorial_status)}
                            </span>
                            {row.gate_pending && (
                              <small className="block">
                                {translate("Menunggu Anda: {gate}", { gate: gateLabel(row.gate_pending) })}
                              </small>
                            )}
                          </TableCell>}
                          {!view.hidden.has("step") && <TableCell data-label={translate("Langkah berjalan")}>{row.progress ? <StageBadge progress={row.progress} /> : "—"}</TableCell>}
                          {!view.hidden.has("updated") && <TableCell data-label={translate("Diperbarui")}>{recent(row.updated_at)}</TableCell>}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </table>
              </div>
              <PagerBar page={page} size={pageSize} total={data.total} onChange={(next) => setQuery({ page: String(next) })} />
            </>
          )
        }
      </Loaded>
    </section>
  );
}

/** Requests whose Video does not exist yet, so the list below cannot show them. */
function WritingRequests() {
  const titleId = useId();
  const work = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/in-progress")), []));
  // A held one is in the hold list above, where it can be retried.
  const items = work.data?.items.filter((item) => !item.video_id && item.progress.state !== "held") ?? [];
  const runner = work.data?.runner;
  // Videos that wait for the runner count too: without it none of them moves.
  const waiting = work.data?.items.some((item) => item.progress.state === "queued" || item.progress.state === "working");
  const silent = runner?.silent && waiting;
  if (work.error && !work.data) return <Failure error={work.error} onRetry={work.reload} />;
  if (items.length === 0 && !silent) return null;
  return (
    <section aria-labelledby={titleId} className="mb-6">
      <h2 id={titleId}>{translate("Video baru yang sedang ditulis")}</h2>
      {silent ? (
        <p role="alert" className="text-warn font-bold">
          {runner.last_seen_at
            ? translate("Penulis video tidak mengambil pekerjaan sejak {time}. Pekerjaan tetap antre; periksa layanan runner di server.", {
                time: recent(runner.last_seen_at),
              })
            : translate("Penulis video belum pernah mengambil pekerjaan. Pekerjaan tetap antre; periksa layanan runner di server.")}
        </p>
      ) : (
        runner?.last_seen_at && (
          <p className="muted">{translate("Penulis video terakhir aktif: {time}", { time: recent(runner.last_seen_at) })}</p>
        )
      )}
      <StageList
        items={items}
        action={(item) =>
          item.task_id && (
            <ReasonAction
              label={translate("Batalkan")}
              subject={item.title}
              required={false}
              run={(reason) =>
                unwrap(
                  api.POST("/v1/owner/studio/tasks/{task_id}/cancel", {
                    params: { path: { task_id: item.task_id as string } },
                    body: { reason },
                  }),
                )
              }
              done={work.reload}
            />
          )
        }
      />
    </section>
  );
}

/** Tasks that stopped before there was a Video, so no Video page can show them. */
function HeldTasks({ tasks }: { tasks: Resource<Schemas["StudioHeldTaskList"]> }) {
  const name = translate("Task hold tanpa Video");
  return (
    <section aria-labelledby="studio-held-h">
      <h2 id="studio-held-h">{name}</h2>
      <Loaded resource={tasks} what={translate("task hold tanpa Video")}>
        {(data) => (
          <>
            {data.total > data.items.length && (
              <p className="text-warn font-bold" role="status">
                {translate("Hanya {limit} task terbaru yang tampil. Selesaikan atau batalkan sebagian untuk melihat sisanya.", {
                  limit: data.items.length,
                })}
              </p>
            )}
            <DataTable
              id="studio_held"
              name={name}
              columns={[
                { key: "kind", label: translate("Jenis") },
                { key: "attempts", label: translate("Percobaan"), amount: true },
                { key: "reason", label: translate("Keterangan") },
                { key: "created", label: translate("Dibuat"), time: true },
                { key: "action", label: translate("Tindakan"), action: true },
              ]}
              first={{ key: "created", order: "desc" }}
              empty={translate("Tidak ada task hold tanpa Video.")}
              rows={data.items.map((task) => {
                const kind = kindLabel(task.kind);
                const reason = (
                  <>
                    {holdText(task.hold_help)}
                    {task.hold_reason?.trim() ? <small className="block muted">{task.hold_reason}</small> : null}
                  </>
                );
                const path = { task_id: task.task_id };
                return {
                  key: task.task_id,
                  cells: [
                    <>
                      {kind}
                      <small className="block muted"><Code>{task.task_id}</Code></small>
                    </>,
                    translate("{attempts} dari {max}", { attempts: task.attempts, max: task.max_attempts }),
                    reason,
                    recent(task.created_at),
                    <span className="actions">
                      <ReasonAction
                        label={translate("Coba lagi")}
                        subject={`${kind} (${task.task_id})`}
                        required={false}
                        suggest={() => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/suggest", { params: { path } }))}
                        run={(why) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/retry", { params: { path }, body: { reason: why } }))}
                        done={tasks.reload}
                      />
                      <ReasonAction
                        label={translate("Batalkan")}
                        subject={`${kind} (${task.task_id})`}
                        required={false}
                        run={(why) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/cancel", { params: { path }, body: { reason: why } }))}
                        done={tasks.reload}
                      />
                    </span>,
                  ],
                  values: [kind, String(task.attempts), `${holdText(task.hold_help)} ${task.hold_reason ?? ""}`, task.created_at, ""],
                  also: `${task.task_id} ${recent(task.created_at)}`,
                };
              })}
            />
          </>
        )}
      </Loaded>
    </section>
  );
}
