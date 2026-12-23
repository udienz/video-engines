import { useCallback, useId, useState, type FormEvent, type MouseEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { TableBody, TableCell, TableHeader, TableRow } from "@/components/ui/table";
import { api, unwrap } from "../../api/client";
import { recent } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { EDITORIAL_STATUSES, editorialLabel, editorialTone } from "../labels";
import { Code, Failure, Loaded, ReasonAction, Table } from "../parts";
import { MODE_KEYS, gateLabel, kindLabel, modeLabel } from "../studioLabels";
import { StageBadge, StageList } from "../StageProgress";
import { useAct } from "../useAct";
import { SortHead, ViewOptions } from "../tableView";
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

const openRow = (href: string) => (event: MouseEvent<HTMLElement>) => {
  if ((event.target as HTMLElement).closest("a, button")) return;
  window.location.hash = href;
};

export function StudioList() {
  const [query, setQuery] = useHashQuery();
  const view = useView("studio_videos", { filters: ["status", "mode"], pageSize: PAGE_SIZE, sorts: [...SORTS] });
  const status = EDITORIAL_STATUSES.find((value) => value === view.filters.status) ?? "";
  const mode = MODE_KEYS.find((value) => value === view.filters.mode) ?? "";
  const sort = SORTS.find((value) => value === view.sort);
  const { order, pageSize = PAGE_SIZE } = view;
  const shown = COLUMNS.filter(([key]) => !view.hidden.has(key));
  const q = query.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const ids = [useId(), useId(), useId()];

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

  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = new FormData(event.currentTarget).get("q");
    setQuery({ q: typeof text === "string" ? text.trim() : "", page: undefined });
  };

  return (
    <div className="grid gap-3">
      <div className="actions">
        <Button asChild>
          <a href="#/studio/baru">{translate("Buat Video")}</a>
        </Button>
      </div>
      <HeldTasks />
      <WritingRequests />
      <section className="panel" aria-labelledby="studio-list-h">
        <header className="panel-head">
          <div>
            <h2 id="studio-list-h">{translate("Daftar Video")}</h2>
            <p>{translate("Judul, status, dan langkah yang berjalan.")}</p>
          </div>
        </header>
        <form onSubmit={search} role="search" className="filter">
          <label htmlFor={ids[0]}>{translate("Status")}</label>
          <NativeSelect id={ids[0]} value={status} onChange={(e) => view.setFilters({ status: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            {EDITORIAL_STATUSES.map((value) => (
              <option key={value} value={value}>
                {editorialLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1]}>{translate("Mode")}</label>
          <NativeSelect id={ids[1]} value={mode} onChange={(e) => view.setFilters({ mode: e.target.value })}>
            <option value="">{translate("Semua")}</option>
            {MODE_KEYS.map((value) => (
              <option key={value} value={value}>
                {modeLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[2]}>{translate("Cari")}</label>
          <Input
            id={ids[2]}
            name="q"
            defaultValue={q}
            key={q}
            maxLength={100}
            placeholder={translate("Judul atau ID")}
          />
          <Button type="submit" variant="outline">
            {translate("Cari")}
          </Button>
        </form>
        <ViewOptions view={view} columns={COLUMNS.slice(1).map(([key, label]) => [key, translate(label)])} />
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
                <div className="scroll" role="region" aria-label={translate("Daftar Video Studio")} tabIndex={0}>
                  <table className="w-full text-sm">
                    <caption className="visually-hidden">{translate("Video Studio")}</caption>
                    <TableHeader>
                      <TableRow>
                        {shown.map(([key, label, by]) => (
                          <SortHead key={key} view={view} sort={by} label={translate(label)} />
                        ))}
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {data.items.map((row) => {
                        const href = `#/studio/${encodeURIComponent(row.video_id)}`;
                        return (
                          <TableRow key={row.video_id} onClick={openRow(href)} className="cursor-pointer">
                            <TableCell>
                              <a href={href}>{row.title}</a>
                              <small className="block muted" translate="no">
                                {row.video_id}
                              </small>
                            </TableCell>
                            {!view.hidden.has("mode") && <TableCell>{modeLabel(row.mode)}</TableCell>}
                            {!view.hidden.has("status") && <TableCell>
                              <span className={`badge ${editorialTone(row.editorial_status)}`}>
                                {editorialLabel(row.editorial_status)}
                              </span>
                              {row.gate_pending && (
                                <small className="block">
                                  {translate("Menunggu Anda: {gate}", { gate: gateLabel(row.gate_pending) })}
                                </small>
                              )}
                            </TableCell>}
                            {!view.hidden.has("step") && <TableCell>{row.progress ? <StageBadge progress={row.progress} /> : "—"}</TableCell>}
                            {!view.hidden.has("updated") && <TableCell>{recent(row.updated_at)}</TableCell>}
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </table>
                </div>
                <p className="muted">
                  {translate("{total} Video, halaman {page} dari {pages}", {
                    total: data.total,
                    page: data.page,
                    pages: Math.max(1, Math.ceil(data.total / pageSize)),
                  })}
                </p>
                <nav className="pages" aria-label={translate("Halaman")}>
                  <Button
                    variant="outline"
                    type="button"
                    disabled={page <= 1}
                    onClick={() => setQuery({ page: String(page - 1) })}
                  >
                    {translate("Sebelumnya")}
                  </Button>
                  <Button
                    variant="outline"
                    type="button"
                    disabled={page * pageSize >= data.total}
                    onClick={() => setQuery({ page: String(page + 1) })}
                  >
                    {translate("Berikutnya")}
                  </Button>
                </nav>
              </>
            )
          }
        </Loaded>
      </section>
      <StudioCosts />
      <StudioProduction />
    </div>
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
    <section aria-labelledby={titleId} className={silent ? "panel alerting" : "panel"}>
      <h2 id={titleId}>{translate("Video baru yang sedang ditulis")}</h2>
      {silent ? (
        <p role="alert">
          {runner.last_seen_at
            ? translate("Runner tidak mengambil pekerjaan sejak {time}. Pekerjaan tetap antre; periksa layanan runner.", {
                time: recent(runner.last_seen_at),
              })
            : translate("Belum ada runner yang pernah mengambil pekerjaan. Pekerjaan tetap antre; periksa layanan runner.")}
        </p>
      ) : (
        runner?.last_seen_at && (
          <p className="muted">{translate("Runner terakhir aktif: {time}", { time: recent(runner.last_seen_at) })}</p>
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

function HeldTasks() {
  const titleId = useId();
  const [page, setPage] = useState(1);
  const tasks = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/held-tasks", {
        params: { query: { without_video: true, page } },
      })),
      [page],
    ),
  );

  function reloadTasks() {
    if (page === 1) tasks.reload();
    else setPage(1);
  }

  const act = useAct(reloadTasks);

  const items = tasks.data?.items ?? [];
  if (tasks.data && items.length === 0) return null;
  return (
    <section aria-labelledby={titleId} className="panel alerting">
      <h2 id={titleId}>{translate("Task hold tanpa Video")}</h2>
      {act.error && <Failure error={act.error} />}
      <Loaded resource={tasks} what={translate("task hold tanpa Video")}>
        {(data) => (
          <>
            <Table
              caption={translate("Task hold tanpa Video")}
              columns={[
                translate("Jenis"),
                translate("Percobaan"),
                translate("Keterangan"),
                translate("Dibuat"),
                translate("Tindakan"),
              ]}
              empty={translate("Tidak ada task hold tanpa Video.")}
              rows={data.items.map((task) => ({
                key: task.task_id,
                cells: [
                  <span key="kind">
                    {kindLabel(task.kind)}
                    <small className="block muted"><Code>{task.task_id}</Code></small>
                  </span>,
                  translate("{attempts} dari {max}", { attempts: task.attempts, max: task.max_attempts }),
                  task.hold_reason?.trim() || translate("Penyebab tidak tercatat."),
                  recent(task.created_at),
                  <span key="actions" className="actions">
                    <ReasonAction
                      label={translate("Coba lagi")}
                      subject={`${kindLabel(task.kind)} (${task.task_id})`}
                      required={false}
                      suggest={() => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/suggest", { params: { path: { task_id: task.task_id } } }))}
                      run={(reason) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/retry", {
                        params: { path: { task_id: task.task_id } },
                        body: { reason },
                      }))}
                      done={reloadTasks}
                    />
                    <ReasonAction
                      label={translate("Batalkan")}
                      subject={`${kindLabel(task.kind)} (${task.task_id})`}
                      required={false}
                      run={(reason) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/cancel", {
                        params: { path: { task_id: task.task_id } },
                        body: { reason },
                      }))}
                      done={reloadTasks}
                    />
                  </span>,
                ],
              }))}
            />
            {(page > 1 || data.total > PAGE_SIZE) && (
              <nav className="pages" aria-label={translate("Halaman task hold tanpa Video")}>
                <Button variant="outline" type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                  {translate("Sebelumnya")}
                </Button>
                <Button variant="outline" type="button" disabled={page * PAGE_SIZE >= data.total} onClick={() => setPage(page + 1)}>
                  {translate("Berikutnya")}
                </Button>
              </nav>
            )}
          </>
        )}
      </Loaded>
    </section>
  );
}
