import { useCallback, useId, useState, type FormEvent, type MouseEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, unwrap } from "../../api/client";
import { recent } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { EDITORIAL_STATUSES, editorialLabel, editorialTone } from "../labels";
import { Code, Failure, Loaded, ReasonAction, Table } from "../parts";
import { MODE_KEYS, gateLabel, kindLabel, modeLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { StudioCosts } from "./StudioCosts";
import { StudioProduction } from "./StudioProduction";

const PAGE_SIZE = 25;
const COLUMNS = ["Video", "Mode", "Status", "Langkah berjalan", "Diperbarui"];

const openRow = (href: string) => (event: MouseEvent<HTMLElement>) => {
  if ((event.target as HTMLElement).closest("a, button")) return;
  window.location.hash = href;
};

export function StudioList() {
  const [query, setQuery] = useHashQuery();
  const status = EDITORIAL_STATUSES.find((value) => value === query.get("status")) ?? "";
  const mode = MODE_KEYS.find((value) => value === query.get("mode")) ?? "";
  const q = query.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const ids = [useId(), useId(), useId()];

  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/studio/videos", {
            params: { query: { status: status || undefined, mode: mode || undefined, q: q || undefined, page } },
          }),
        ),
      [status, mode, q, page],
    ),
  );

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
      <section className="panel" aria-labelledby="studio-list-h">
        <header className="panel-head">
          <div>
            <h2 id="studio-list-h">{translate("Daftar Video")}</h2>
            <p>{translate("Judul, status, dan langkah yang berjalan.")}</p>
          </div>
        </header>
        <form onSubmit={search} role="search" className="filter">
          <label htmlFor={ids[0]}>{translate("Status")}</label>
          <NativeSelect id={ids[0]} value={status} onChange={(e) => setQuery({ status: e.target.value, page: undefined })}>
            <option value="">{translate("Semua")}</option>
            {EDITORIAL_STATUSES.map((value) => (
              <option key={value} value={value}>
                {editorialLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1]}>{translate("Mode")}</label>
          <NativeSelect id={ids[1]} value={mode} onChange={(e) => setQuery({ mode: e.target.value, page: undefined })}>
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
                        {COLUMNS.map((name) => (
                          <TableHead key={name} scope="col">
                            {translate(name)}
                          </TableHead>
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
                            <TableCell>{modeLabel(row.mode)}</TableCell>
                            <TableCell>
                              <span className={`badge ${editorialTone(row.editorial_status)}`}>
                                {editorialLabel(row.editorial_status)}
                              </span>
                              {row.gate_pending && (
                                <small className="block">
                                  {translate("Menunggu Anda: {gate}", { gate: gateLabel(row.gate_pending) })}
                                </small>
                              )}
                            </TableCell>
                            <TableCell>{row.active_task ? kindLabel(row.active_task) : "—"}</TableCell>
                            <TableCell>{recent(row.updated_at)}</TableCell>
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
                    pages: Math.max(1, Math.ceil(data.total / PAGE_SIZE)),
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
                    disabled={page * PAGE_SIZE >= data.total}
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
