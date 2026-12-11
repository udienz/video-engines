import {
  useCallback,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent, when } from "../format";
import { useResource } from "../hooks";
import { editorialLabel, editorialTone } from "../labels";
import { Code, Failure, Loaded, Table } from "../parts";
import { diffLines } from "../studioDiff";
import {
  gateLabel,
  gateStatusLabel,
  gateStatusTone,
  kindLabel,
  modeLabel,
  taskStatusLabel,
  taskStatusTone,
} from "../studioLabels";

type Detail = Schemas["StudioVideoDetail"];

/** Runs one write, shows its failure, and reloads the page data when it succeeds. */
function useAct(reload: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const run = async (action: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    try {
      await action();
      reload();
    } catch (failure) {
      setError(failure as Error);
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

/** A destructive action asks once, in place, and says what it will do. */
function Confirm({
  label,
  question,
  confirmLabel,
  disabled,
  onConfirm,
}: {
  label: string;
  question: string;
  confirmLabel: string;
  disabled: boolean;
  onConfirm: () => void;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <Button variant="outline" type="button" disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </Button>
    );
  }
  return (
    <span role="group" aria-label={question} className="actions">
      <span>{question}</span>
      <Button
        type="button"
        variant="destructive"
        disabled={disabled}
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {confirmLabel}
      </Button>
      <Button type="button" variant="outline" onClick={() => setAsking(false)}>
        Batal
      </Button>
    </span>
  );
}

function ScriptGate({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  const [asking, setAsking] = useState(false);
  const notes = useId();
  const decide = (decision: "approve" | "request_changes" | "reject", text?: string) =>
    act.run(() =>
      unwrap(
        api.POST("/v1/owner/studio/videos/{video_id}/gates/script_review", {
          params: { path: { video_id: video.video_id } },
          body: { decision, notes: text ?? null },
        }),
      ),
    );
  return (
    <section className="panel" aria-labelledby={`${notes}-title`}>
      <h2 id={`${notes}-title`}>Naskah menunggu persetujuan</h2>
      <p>Baca tab Naskah dan Storyboard, lalu putuskan. Menyetujui langsung menyusun paket.</p>
      {asking ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const text = new FormData(event.currentTarget).get("notes");
            void decide("request_changes", typeof text === "string" ? text.trim() : "");
            setAsking(false);
          }}
        >
          <div className="field wide">
            <label htmlFor={notes}>Apa yang perlu diubah?</label>
            <Textarea id={notes} name="notes" required rows={5} maxLength={20000} autoFocus />
          </div>
          <div className="actions">
            <Button type="submit" disabled={act.busy}>
              Kirim catatan revisi
            </Button>
            <Button type="button" variant="outline" onClick={() => setAsking(false)}>
              Batal
            </Button>
          </div>
        </form>
      ) : (
        <div className="actions">
          <Button type="button" disabled={act.busy} onClick={() => void decide("approve")}>
            Setujui naskah
          </Button>
          <Button type="button" variant="outline" disabled={act.busy} onClick={() => setAsking(true)}>
            Minta revisi
          </Button>
          <Confirm
            label="Tolak"
            question="Tolak dan tutup Video ini?"
            confirmLabel="Ya, tolak"
            disabled={act.busy}
            onConfirm={() => void decide("reject")}
          />
        </div>
      )}
    </section>
  );
}

function HandoffGate({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  const decide = (decision: "approve" | "reject") =>
    act.run(() =>
      unwrap(
        api.POST("/v1/owner/studio/videos/{video_id}/gates/pre_handoff", {
          params: { path: { video_id: video.video_id } },
          body: { decision },
        }),
      ),
    );
  return (
    <section className="panel">
      <h2>Paket menunggu pengiriman</h2>
      <p>Paket sudah lolos gerbang editorial. Menyetujui mengirimnya ke Video Engines.</p>
      <div className="actions">
        <Button type="button" disabled={act.busy} onClick={() => void decide("approve")}>
          Setujui pengiriman
        </Button>
        <Confirm
          label="Tolak"
          question="Tolak dan tutup Video ini?"
          confirmLabel="Ya, tolak"
          disabled={act.busy}
          onConfirm={() => void decide("reject")}
        />
      </div>
    </section>
  );
}

function Summary({ video }: { video: Detail }) {
  return (
    <>
      <dl className="facts">
        <dt>Preset</dt>
        <dd translate="no">{video.preset_key}</dd>
        <dt>Bahasa</dt>
        <dd translate="no">{video.language}</dd>
        <dt>Mode</dt>
        <dd>{modeLabel(video.mode)}</dd>
        <dt>Revisi Video</dt>
        <dd>{video.video_revision}</dd>
        <dt>Topik</dt>
        <dd translate="no">{video.topic_id}</dd>
      </dl>
      <h3>Gerbang</h3>
      <Table
        caption="Gerbang Video"
        columns={["Gerbang", "Revisi", "Status", "Diputuskan oleh", "Alasan"]}
        empty="Belum ada gerbang."
        rows={video.gates.map((gate, index) => ({
          key: index,
          cells: [
            gateLabel(gate.gate),
            gate.video_revision,
            <span key="s" className={`badge ${gateStatusTone(gate.status)}`}>
              {gateStatusLabel(gate.status)}
            </span>,
            gate.decided_by ?? "—",
            gate.reason ?? "—",
          ],
        }))}
      />
    </>
  );
}

/** The body of one document version, loaded on demand. */
function useDocument(videoId: string, path: string | undefined, version?: number) {
  return useResource(
    useCallback(
      () =>
        path
          ? unwrap(
              api.GET("/v1/owner/studio/videos/{video_id}/document", {
                params: { path: { video_id: videoId }, query: { path, version } },
              }),
            )
          : Promise.resolve(undefined),
      [videoId, path, version],
    ),
    false,
  );
}

function Script({ video }: { video: Detail }) {
  const path = video.documents.find((doc) => doc.kind === "deliverable")?.path;
  const [version, setVersion] = useState<number>();
  const [against, setAgainst] = useState<number | "">("");
  const ids = [useId(), useId()];
  const current = useDocument(video.video_id, path, version);
  const other = useDocument(video.video_id, against === "" ? undefined : path, against === "" ? undefined : against);
  const versions = current.data?.versions ?? [];
  const diff = useMemo(
    () => (current.data && other.data ? diffLines(other.data.body, current.data.body) : undefined),
    [current.data, other.data],
  );
  return (
    <>
      <h3>Input asli</h3>
      {video.input ? <pre className="script">{video.input.input_text}</pre> : <p className="empty">Tidak ada input tercatat.</p>}
      <h3>Naskah editorial</h3>
      {!path ? (
        <p className="empty">Naskah belum ditulis.</p>
      ) : (
        <Loaded resource={current} what="naskah">
          {(doc) =>
            doc && (
              <>
                <div className="filter">
                  <label htmlFor={ids[0]}>Versi</label>
                  <NativeSelect
                    id={ids[0]}
                    value={doc.version}
                    onChange={(e) => {
                      setVersion(Number(e.target.value));
                      setAgainst("");
                    }}
                  >
                    {versions.map((item) => (
                      <option key={item.version} value={item.version}>
                        Versi {item.version} · {when(item.created_at)}
                      </option>
                    ))}
                  </NativeSelect>
                  {versions.length > 1 && (
                    <>
                      <label htmlFor={ids[1]}>Bandingkan dengan</label>
                      <NativeSelect
                        id={ids[1]}
                        value={against}
                        onChange={(e) => setAgainst(e.target.value ? Number(e.target.value) : "")}
                      >
                        <option value="">Tidak dibandingkan</option>
                        {versions
                          .filter((item) => item.version !== doc.version)
                          .map((item) => (
                            <option key={item.version} value={item.version}>
                              Versi {item.version}
                            </option>
                          ))}
                      </NativeSelect>
                    </>
                  )}
                </div>
                {diff ? (
                  <pre className="script diff" aria-label={`Perbedaan versi ${against} ke versi ${doc.version}`}>
                    {diff.map((line, index) => (
                      <span key={index} className={`line ${line.kind}`}>
                        <span aria-hidden="true">{line.kind === "add" ? "+ " : line.kind === "del" ? "- " : "  "}</span>
                        {line.kind === "add" && <span className="visually-hidden">Ditambah: </span>}
                        {line.kind === "del" && <span className="visually-hidden">Dihapus: </span>}
                        {line.text}
                        {"\n"}
                      </span>
                    ))}
                  </pre>
                ) : (
                  <pre className="script">{doc.body}</pre>
                )}
              </>
            )
          }
        </Loaded>
      )}
    </>
  );
}

type Scene = { id: string; narration: string; screen_text?: string; assets?: unknown[] };

function Storyboard({ video }: { video: Detail }) {
  const path = video.documents.find((doc) => doc.kind === "scenes")?.path;
  const doc = useDocument(video.video_id, path);
  if (!path) return <p className="empty">Storyboard belum dibuat.</p>;
  return (
    <Loaded resource={doc} what="storyboard">
      {(found) => {
        let scenes: Scene[];
        try {
          scenes = (JSON.parse(found?.body ?? "{}") as { scenes?: Scene[] }).scenes ?? [];
        } catch {
          return <p className="failure">scenes.json tidak bisa dibaca.</p>;
        }
        return (
          <Table
            caption="Scene"
            columns={["Scene", "Teks layar", "Narasi", "Aset"]}
            empty="Belum ada scene."
            rows={scenes.map((scene) => ({
              key: scene.id,
              cells: [
                <Code key="i">{scene.id}</Code>,
                scene.screen_text || "—",
                scene.narration,
                scene.assets?.length ?? 0,
              ],
            }))}
          />
        );
      }}
    </Loaded>
  );
}

function Assets({ video }: { video: Detail }) {
  return (
    <Table
      caption="Aset"
      columns={["Berkas", "Peran", "Terkunci", "Dibuat"]}
      empty="Belum ada aset."
      rows={video.assets.map((asset) => ({
        key: asset.path,
        cells: [<Code key="p">{asset.path}</Code>, asset.role, asset.locked ? "Ya" : "Tidak", recent(asset.created_at)],
      }))}
    />
  );
}

function Tasks({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  const post = (path: "/v1/owner/studio/tasks/{task_id}/retry" | "/v1/owner/studio/tasks/{task_id}/cancel", id: string) =>
    act.run(() => unwrap(api.POST(path, { params: { path: { task_id: id } } })));
  const open = video.tasks.some((t) => ["queued", "claimed", "hold"].includes(t.status) && t.kind === "package");
  const canPackage = ["approved", "on_hold"].includes(video.editorial_status) && !open;
  return (
    <>
      <Table
        caption="Task"
        columns={["Jenis", "Status", "Percobaan", "Keterangan", "Dimulai", "Tindakan"]}
        empty="Belum ada task."
        rows={video.tasks.map((task) => ({
          key: task.task_id,
          cells: [
            kindLabel(task.kind),
            <span key="s" className={`badge ${taskStatusTone(task.status)}`}>
              {taskStatusLabel(task.status)}
            </span>,
            `${task.attempts} dari ${task.max_attempts}`,
            task.hold_reason ?? "—",
            recent(task.created_at),
            <span key="a" className="actions">
              {task.status === "hold" && (
                <Button type="button" variant="outline" disabled={act.busy} onClick={() => void post("/v1/owner/studio/tasks/{task_id}/retry", task.task_id)}>
                  Coba lagi
                </Button>
              )}
              {["queued", "hold"].includes(task.status) && (
                <Button type="button" variant="outline" disabled={act.busy} onClick={() => void post("/v1/owner/studio/tasks/{task_id}/cancel", task.task_id)}>
                  Batalkan
                </Button>
              )}
            </span>,
          ],
        }))}
      />
      {canPackage && (
        <div className="actions">
          <Button
            type="button"
            disabled={act.busy}
            onClick={() =>
              void act.run(() =>
                unwrap(
                  api.POST("/v1/owner/studio/videos/{video_id}/tasks", {
                    params: { path: { video_id: video.video_id } },
                    body: { kind: "package" },
                  }),
                ),
              )
            }
          >
            Susun paket ulang
          </Button>
        </div>
      )}
    </>
  );
}

function Production({ video }: { video: Detail }) {
  const packages = (video.production?.packages ?? []) as { package_revision: string; status: string }[];
  return (
    <>
      {packages.length === 0 ? (
        <p className="empty">Belum ada paket yang diterima Video Engines.</p>
      ) : (
        <Table
          caption="Paket di Video Engines"
          columns={["Revisi paket", "Status"]}
          empty=""
          rows={packages.map((item) => ({ key: item.package_revision, cells: [<Code key="r">{item.package_revision}</Code>, item.status] }))}
        />
      )}
      <p>
        <a href={`#/inventaris/video/${encodeURIComponent(video.video_id)}`}>Buka di Inventaris</a>
      </p>
    </>
  );
}

const TABS = [
  ["ringkasan", "Ringkasan"],
  ["naskah", "Naskah"],
  ["storyboard", "Storyboard"],
  ["aset", "Aset"],
  ["task", "Task"],
  ["produksi", "Produksi"],
] as const;
type TabKey = (typeof TABS)[number][0];

function Tabs({ panels }: { panels: Record<TabKey, ReactNode> }) {
  const [open, setOpen] = useState<TabKey>("ringkasan");
  const base = useId();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = TABS[(index + step + TABS.length) % TABS.length][0];
    setOpen(next);
    refs.current[next]?.focus();
  };
  return (
    <div className="tabs">
      <div role="tablist" aria-label="Isi Video">
        {TABS.map(([key, label], index) => (
          <button
            key={key}
            ref={(node) => {
              refs.current[key] = node;
            }}
            id={`${base}-tab-${key}`}
            type="button"
            role="tab"
            aria-selected={open === key}
            aria-controls={`${base}-panel-${key}`}
            tabIndex={open === key ? 0 : -1}
            onClick={() => setOpen(key)}
            onKeyDown={(event) => move(event, index)}
          >
            {label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${base}-panel-${open}`} aria-labelledby={`${base}-tab-${open}`}>
        {panels[open]}
      </div>
    </div>
  );
}

function Body({ video, reload }: { video: Detail; reload: () => void }) {
  const act = useAct(reload);
  const pending = (gate: string) => video.gates.some((g) => g.gate === gate && g.status === "pending" && g.video_revision === video.video_revision);
  const abandonable = !["approved_for_handoff", "rejected", "superseded"].includes(video.editorial_status);
  return (
    <div className="panel">
      <header>
        <h2>{video.title}</h2>
        <p>
          <span className={`badge ${editorialTone(video.editorial_status)}`}>{editorialLabel(video.editorial_status)}</span>{" "}
          <Code>{video.video_id}</Code>
        </p>
      </header>
      {act.error && <Failure error={act.error} />}
      {video.editorial_status === "in_review" && pending("script_review") && <ScriptGate video={video} act={act} />}
      {pending("pre_handoff") && <HandoffGate video={video} act={act} />}
      <Tabs
        panels={{
          ringkasan: <Summary video={video} />,
          naskah: <Script video={video} />,
          storyboard: <Storyboard video={video} />,
          aset: <Assets video={video} />,
          task: <Tasks video={video} act={act} />,
          produksi: <Production video={video} />,
        }}
      />
      {abandonable && (
        <div className="actions">
          <Confirm
            label="Hentikan Video ini"
            question="Hentikan dan tutup Video ini? Task yang antre dibatalkan."
            confirmLabel="Ya, hentikan"
            disabled={act.busy}
            onConfirm={() =>
              void act.run(() =>
                unwrap(
                  api.POST("/v1/owner/studio/videos/{video_id}/abandon", {
                    params: { path: { video_id: video.video_id } },
                  }),
                ),
              )
            }
          />
        </div>
      )}
    </div>
  );
}

export function StudioVideo({ videoId }: { videoId: string }) {
  const video = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  return (
    <Loaded resource={video} what="Video">
      {(data) => <Body video={data} reload={video.reload} />}
    </Loaded>
  );
}
