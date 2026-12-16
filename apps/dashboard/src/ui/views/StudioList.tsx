import { useCallback, useId, useState, type FormEvent, type MouseEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, unwrap } from "../../api/client";
import { recent } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { EDITORIAL_STATUSES, editorialLabel, editorialTone } from "../labels";
import { Code, Failure, Loaded, ReasonAction, Table } from "../parts";
import { MODE_KEYS, gateLabel, kindLabel, modeLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { StudioCosts } from "./StudioCosts";

const PAGE_SIZE = 25;
const COLUMNS = ["Video", "Preset", "Bahasa", "Mode", "Status", "Sedang berjalan", "Diperbarui"];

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
    <div className="panel">
      <div className="actions">
        <Button asChild>
          <a href="#/studio/baru">Buat Video</a>
        </Button>
      </div>
      <div className="filter">
        <label htmlFor={ids[0]}>Status</label>
        <NativeSelect id={ids[0]} value={status} onChange={(e) => setQuery({ status: e.target.value, page: undefined })}>
          <option value="">Semua</option>
          {EDITORIAL_STATUSES.map((value) => (
            <option key={value} value={value}>
              {editorialLabel(value)}
            </option>
          ))}
        </NativeSelect>
        <label htmlFor={ids[1]}>Mode</label>
        <NativeSelect id={ids[1]} value={mode} onChange={(e) => setQuery({ mode: e.target.value, page: undefined })}>
          <option value="">Semua</option>
          {MODE_KEYS.map((value) => (
            <option key={value} value={value}>
              {modeLabel(value)}
            </option>
          ))}
        </NativeSelect>
        <form onSubmit={search} role="search" className="filter">
          <label htmlFor={ids[2]}>Cari</label>
          <Input id={ids[2]} name="q" defaultValue={q} key={q} maxLength={100} placeholder="Judul atau ID" />
          <Button type="submit" variant="outline">
            Cari
          </Button>
        </form>
      </div>
      <Loaded resource={list} what="daftar Video">
        {(data) =>
          data.items.length === 0 ? (
            <p className="empty">
              {status || mode || q ? "Tidak ada Video yang cocok dengan filter ini." : "Belum ada Video. Buat yang pertama."}
            </p>
          ) : (
            <>
              <div className="scroll" role="region" aria-label="Daftar Video Studio" tabIndex={0}>
                <table className="w-full text-sm">
                  <caption className="visually-hidden">Video Studio</caption>
                  <TableHeader>
                    <TableRow>
                      {COLUMNS.map((name) => (
                        <TableHead key={name} scope="col">
                          {name}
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
                          <TableCell translate="no">{row.preset_key}</TableCell>
                          <TableCell translate="no">{row.language}</TableCell>
                          <TableCell>{modeLabel(row.mode)}</TableCell>
                          <TableCell>
                            <span className={`badge ${editorialTone(row.editorial_status)}`}>
                              {editorialLabel(row.editorial_status)}
                            </span>
                            {row.gate_pending && (
                              <small className="block">Menunggu Anda: {gateLabel(row.gate_pending)}</small>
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
                {data.total} Video, halaman {data.page} dari {Math.max(1, Math.ceil(data.total / PAGE_SIZE))}
              </p>
              <nav className="pages" aria-label="Halaman">
                <Button
                  variant="outline"
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setQuery({ page: String(page - 1) })}
                >
                  Sebelumnya
                </Button>
                <Button
                  variant="outline"
                  type="button"
                  disabled={page * PAGE_SIZE >= data.total}
                  onClick={() => setQuery({ page: String(page + 1) })}
                >
                  Berikutnya
                </Button>
              </nav>
            </>
          )
        }
      </Loaded>
      <HeldTasks />
      <StudioCosts />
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
  const cancel = (taskId: string) => act.run(() => unwrap(api.POST(
    "/v1/owner/studio/tasks/{task_id}/cancel", { params: { path: { task_id: taskId } } },
  )));

  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId}>Task hold tanpa Video</h2>
      {act.error && <Failure error={act.error} />}
      <Loaded resource={tasks} what="task hold tanpa Video">
        {(data) => (
          <>
            <Table
              caption="Task hold tanpa Video"
              columns={["Jenis", "Percobaan", "Keterangan", "Dibuat", "Tindakan"]}
              empty="Tidak ada task hold tanpa Video."
              rows={data.items.map((task) => ({
                key: task.task_id,
                cells: [
                  <span key="kind">
                    {kindLabel(task.kind)}
                    <small className="block muted"><Code>{task.task_id}</Code></small>
                  </span>,
                  `${task.attempts} dari ${task.max_attempts}`,
                  task.hold_reason?.trim() || "Penyebab tidak tercatat.",
                  recent(task.created_at),
                  <span key="actions" className="actions">
                    <ReasonAction
                      label="Coba lagi"
                      subject={`${kindLabel(task.kind)} (${task.task_id})`}
                      required
                      run={(reason) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/retry", {
                        params: { path: { task_id: task.task_id } },
                        body: { reason },
                      }))}
                      done={reloadTasks}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      aria-label={`Batalkan ${kindLabel(task.kind)} (${task.task_id})`}
                      disabled={act.busy}
                      onClick={() => void cancel(task.task_id)}
                    >
                      Batalkan
                    </Button>
                  </span>,
                ],
              }))}
            />
            {(page > 1 || data.total > PAGE_SIZE) && (
              <nav className="pages" aria-label="Halaman task hold tanpa Video">
                <Button variant="outline" type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                  Sebelumnya
                </Button>
                <Button variant="outline" type="button" disabled={page * PAGE_SIZE >= data.total} onClick={() => setPage(page + 1)}>
                  Berikutnya
                </Button>
              </nav>
            )}
          </>
        )}
      </Loaded>
    </section>
  );
}
