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
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { editorialLabel, editorialTone } from "../labels";
import { Code, Failure, Loaded, ReasonAction, Table } from "../parts";
import { fromStudio, holdText, nextStep, type Action } from "../nextStep";
import { diffLines } from "../studioDiff";
import { Confirm } from "../studioActions";
import { StageSteps } from "../StageProgress";
import { useAct } from "../useAct";
import { humanoidReason } from "../visual-assets/api";
import { NextStepPanel } from "./NextStep";
import { PublicationMetadata } from "./PublicationMetadata";
import { Review } from "./Review";
import { Audio } from "./StudioAudio";
import { Languages } from "./StudioLanguages";
import { Scenes } from "./StudioScenes";
import { StudioVisuals } from "./StudioVisuals";
import { Corrections } from "./StudioCorrections";
import { StudioDocuments } from "./StudioDocuments";
import { Spend, Tokens } from "./StudioProduction";
import { PresetChoice } from "./StudioPreset";
import { VoiceChoice } from "./StudioVoice";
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

/** The script decision: approve, ask for changes with notes, or reject. */
function ScriptGate({
  video,
  act,
  changesOnly = false,
}: {
  video: Detail;
  act: ReturnType<typeof useAct>;
  /** Only corrections are available for a rejected or automatically approved script. */
  changesOnly?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const notes = useId();
  const decide = (decision: "approve" | "request_changes" | "reject", text?: string) =>
      unwrap(
        api.POST("/v1/owner/studio/videos/{video_id}/gates/script_review", {
          params: { path: { video_id: video.video_id } },
          body: { decision, notes: text ?? null },
        }),
      );
  return (
    <>
      {asking ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const text = new FormData(event.currentTarget).get("notes");
            void act.run(() => decide("request_changes", typeof text === "string" ? text.trim() : ""));
            setAsking(false);
          }}
        >
          <div className="field wide">
            <label htmlFor={notes}>{translate("Apa yang perlu diubah?")}</label>
            <Textarea id={notes} name="notes" required rows={5} maxLength={20000} autoFocus />
            <span className="muted">
              {translate(
                "Sebut sasaran dan nilainya, mis. resolusi jadi 1080x1920 atau durasi 45 detik. Catatan bebas dibaca AI apa adanya.",
              )}
            </span>
          </div>
          <div className="actions">
            <Button type="submit" disabled={act.busy}>
              {translate("Kirim catatan revisi")}
            </Button>
            <Button type="button" variant="outline" onClick={() => setAsking(false)}>
              {translate("Batal")}
            </Button>
          </div>
        </form>
      ) : changesOnly ? (
        <div className="actions">
          <Button type="button" variant="outline" disabled={act.busy} onClick={() => setAsking(true)}>
            {translate("Minta perubahan naskah")}
          </Button>
          <span className="muted">
            {!fromStudio(video).scriptAuto
              ? translate("Naskah hasil revisi perlu Anda setujui sebelum paket dibuat.")
              : translate("Naskah lolos otomatis. Revisinya disusun menjadi paket baru tanpa persetujuan lagi.")}
          </span>
        </div>
      ) : (
        <div className="actions">
          <Button type="button" disabled={act.busy} onClick={() => void act.run(() => decide("approve"))}>
            {translate("Setujui naskah")}
          </Button>
          <Button type="button" variant="outline" disabled={act.busy} onClick={() => setAsking(true)}>
            {translate("Minta revisi")}
          </Button>
          <ReasonAction
            label={translate("Tolak")}
            subject={translate("naskah")}
            required
            run={(reason) => decide("reject", reason)}
            done={act.reload}
          />
        </div>
      )}
    </>
  );
}

function HandoffGate({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  const decide = (decision: "approve" | "reject", reason?: string) =>
      unwrap(
        api.POST("/v1/owner/studio/videos/{video_id}/gates/pre_handoff", {
          params: { path: { video_id: video.video_id } },
          body: { decision, reason },
        }),
      );
  return (
    <div className="actions">
      <Button type="button" disabled={act.busy} onClick={() => void act.run(() => decide("approve"))}>
        {translate("Setujui pengiriman")}
      </Button>
      <ReasonAction
        label={translate("Tolak")}
        subject={translate("pengiriman")}
        required
        run={(reason) => decide("reject", reason)}
        done={act.reload}
      />
    </div>
  );
}

/** Where the Video stops by itself, and why a person is or is not needed. */
function stopLabel(video: Pick<Detail, "shadow" | "mode">): string {
  if (video.shadow) return translate("Persetujuan naskah (Video shadow, tidak pernah dikirim)");
  if (video.mode === "automatic")
    return translate("Siap terbit: naskah dan paket berjalan sendiri, Anda yang menerbitkan");
  return translate("Siap terbit, dengan persetujuan Anda di gerbang mode ini");
}

/** The AI tokens and money of every task of this Video so far, failed attempts included. */
function AiUse({ videoId }: { videoId: string }) {
  const use = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/production/{video_id}", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  const pending = use.error ? <Failure error={use.error} /> : "…";
  return (
    <>
      <dt>{translate("Token AI")}</dt>
      <dd>{use.data ? <Tokens row={use.data.video} /> : pending}</dd>
      <dt>{translate("Biaya AI")}</dt>
      <dd>{use.data ? <Spend row={use.data.video} /> : pending}</dd>
    </>
  );
}

function Summary({ video, reload }: { video: Detail; reload: () => void }) {
  return (
    <>
      <dl className="facts">
        <dt>{translate("Format")}</dt>
        <dd>
          <PresetChoice
            videoId={video.video_id}
            current={video.preset_key}
            locked={video.owner !== "studio" || ["approved_for_handoff", "rejected", "superseded"].includes(video.editorial_status)}
            onChanged={reload}
          />
        </dd>
        <dt>{translate("Bahasa")}</dt>
        <dd translate="no">{video.language}</dd>
        <dt>{translate("Mode")}</dt>
        <dd>{modeLabel(video.mode)}</dd>
        <dt>{translate("Berhenti di")}</dt>
        <dd>{stopLabel(video)}</dd>
        <dt>{translate("Revisi Video")}</dt>
        <dd>{video.video_revision}</dd>
        <dt>{translate("Topik")}</dt>
        <dd translate="no">{video.topic_id}</dd>
        <AiUse videoId={video.video_id} />
      </dl>
      <h3>{translate("Gerbang")}</h3>
      <Table
        caption={translate("Gerbang Video")}
        columns={[
          translate("Gerbang"),
          translate("Revisi"),
          translate("Status"),
          translate("Diputuskan oleh"),
          translate("Alasan"),
        ]}
        empty={translate("Belum ada gerbang.")}
        rows={video.gates.map((gate, index) => ({
          key: index,
          cells: [
            gateLabel(gate.gate),
            gate.video_revision,
            <span key="s" className={`badge ${gateStatusTone(gate.status)}`}>
              {gateStatusLabel(gate.status)}
            </span>,
            gate.decided_by ?? "—",
            [gate.reason, ...(gate.problems ?? [])].filter(Boolean).join(" · ") || "—",
          ],
        }))}
      />
      <Languages video={video} reloadVideo={reload} />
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
      <h3>{translate("Input asli")}</h3>
      {video.input ? <pre className="script">{video.input.input_text}</pre> : <p className="empty">{translate("Tidak ada input tercatat.")}</p>}
      <h3>{translate("Naskah editorial")}</h3>
      {!path ? (
        <p className="empty">{translate("Naskah belum ditulis.")}</p>
      ) : (
        <Loaded resource={current} what={translate("naskah")}>
          {(doc) =>
            doc && (
              <>
                <div className="filter">
                  <label htmlFor={ids[0]}>{translate("Versi")}</label>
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
                        {translate("Versi {version} · {when}", { version: item.version, when: when(item.created_at) })}
                      </option>
                    ))}
                  </NativeSelect>
                  {versions.length > 1 && (
                    <>
                      <label htmlFor={ids[1]}>{translate("Bandingkan dengan")}</label>
                      <NativeSelect
                        id={ids[1]}
                        value={against}
                        onChange={(e) => setAgainst(e.target.value ? Number(e.target.value) : "")}
                      >
                        <option value="">{translate("Tidak dibandingkan")}</option>
                        {versions
                          .filter((item) => item.version !== doc.version)
                          .map((item) => (
                            <option key={item.version} value={item.version}>
                              {translate("Versi {version}", { version: item.version })}
                            </option>
                          ))}
                      </NativeSelect>
                    </>
                  )}
                </div>
                {diff ? (
                  <pre
                    className="script diff"
                    aria-label={translate("Perbedaan versi {from} ke versi {to}", {
                      from: against,
                      to: doc.version,
                    })}
                  >
                    {diff.map((line, index) => (
                      <span key={index} className={`line ${line.kind}`}>
                        <span aria-hidden="true">{line.kind === "add" ? "+ " : line.kind === "del" ? "- " : "  "}</span>
                        {line.kind === "add" && <span className="visually-hidden">{translate("Ditambah:")} </span>}
                        {line.kind === "del" && <span className="visually-hidden">{translate("Dihapus:")} </span>}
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
  if (!path) return <p className="empty">{translate("Storyboard belum dibuat.")}</p>;
  return (
    <Loaded resource={doc} what={translate("storyboard")}>
      {(found) => {
        let scenes: Scene[];
        try {
          scenes = (JSON.parse(found?.body ?? "{}") as { scenes?: Scene[] }).scenes ?? [];
        } catch {
          return <p className="failure">{translate("scenes.json tidak bisa dibaca.")}</p>;
        }
        return (
          <Table
            caption={translate("Scene")}
            columns={[translate("Scene"), translate("Teks layar"), translate("Narasi"), translate("Aset")]}
            empty={translate("Belum ada scene.")}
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
      caption={translate("Aset")}
      columns={[translate("Berkas"), translate("Peran"), translate("Terkunci"), translate("Dibuat")]}
      empty={translate("Belum ada aset.")}
      rows={video.assets.map((asset) => ({
        key: asset.path,
        cells: [
          <Code key="p">{asset.path}</Code>,
          asset.role,
          asset.locked ? translate("Ya") : translate("Tidak"),
          recent(asset.created_at),
        ],
      }))}
    />
  );
}

function Tasks({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  const open = video.tasks.some((t) => ["queued", "claimed", "hold"].includes(t.status) && t.kind === "package");
  const canPackage = ["approved", "on_hold"].includes(video.editorial_status) && !open;
  // The newest task of each kind is the one that decides what happens next; the rest is history.
  const newest = new Map<string, Detail["tasks"][number]>();
  for (const task of video.tasks) newest.set(task.kind, task);
  const current = [...newest.values()];
  const history = video.tasks.filter((task) => !current.includes(task));
  const row = (task: Detail["tasks"][number]) => ({
    key: task.task_id,
    cells: [
      kindLabel(task.kind),
      <span key="s" className={`badge ${taskStatusTone(task.status)}`}>
        {taskStatusLabel(task.status)}
      </span>,
      translate("{attempts} dari {max}", { attempts: task.attempts, max: task.max_attempts }),
      task.over_limit ? (
        <span key="limit">
          {translate("Menunggu karena batas biaya atau token AI tercapai.")}{" "}
          <a href="#/pengaturan/ai">{translate("Ubah batas di Pengaturan")}</a>
        </span>
      ) : task.status === "failed"
        ? `${task.hold_reason || translate("Penyebab tidak tercatat.")} ${translate("Task sudah berakhir. Ikuti langkah pemulihan Video untuk membuat task baru.")}`
        : task.hold_help ? (
            <span key="held">
              {holdText(task.hold_help)}
              {task.hold_reason?.trim() ? <small className="block muted">{task.hold_reason}</small> : null}
            </span>
          ) : task.hold_reason?.trim() || (task.status === "hold" ? (
            <span key="missing">
              {translate("Penyebab tidak tercatat. Minta administrator memeriksa log penulis video untuk task")}{" "}
              <Code>{task.task_id}</Code>.
            </span>
          ) : task.kind === "package" && task.status === "succeeded" && video.editorial_status === "on_hold"
            ? translate("Pemeriksaan paket selesai, tetapi paket belum diterima. Lihat Langkah berikutnya di atas.")
            : "—"),
      recent(task.created_at),
      <span key="a" className="actions">
        {task.allowed_actions.includes("retry") && (
          <ReasonAction
            label={translate("Coba lagi")}
            subject={kindLabel(task.kind)}
            required={false}
            initial={translate("Antrekan lagi task {task}.", { task: kindLabel(task.kind) })}
            suggest={() => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/suggest", { params: { path: { task_id: task.task_id } } }))}
            run={(reason) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/retry", {
              params: { path: { task_id: task.task_id } },
              body: { reason },
            }))}
            done={act.reload}
          />
        )}
        {task.allowed_actions.includes("cancel") && (
          <ReasonAction
            label={translate("Batalkan")}
            subject={kindLabel(task.kind)}
            required={false}
            run={(reason) => unwrap(api.POST("/v1/owner/studio/tasks/{task_id}/cancel", {
              params: { path: { task_id: task.task_id } },
              body: { reason },
            }))}
            done={act.reload}
          />
        )}
      </span>,
    ],
  });
  return (
    <>
      <Table
        caption={translate("Task terbaru per jenis")}
        columns={[
          translate("Jenis"),
          translate("Status"),
          translate("Percobaan"),
          translate("Keterangan"),
          translate("Dimulai"),
          translate("Tindakan"),
        ]}
        empty={translate("Belum ada task.")}
        rows={current.map(row)}
      />
      {history.length > 0 && (
        <details className="advanced">
          <summary>{translate("Riwayat task sebelumnya ({count})", { count: history.length })}</summary>
          <Table
            caption={translate("Task sebelumnya")}
            columns={[
              translate("Jenis"),
              translate("Status"),
              translate("Percobaan"),
              translate("Keterangan"),
              translate("Dimulai"),
              translate("Tindakan"),
            ]}
            empty={translate("Belum ada task.")}
            rows={history.map(row)}
          />
        </details>
      )}
      {canPackage && <Repackage video={video} act={act} />}
      {(video.editorial_status === "on_hold" || video.tasks.some((task) => task.status === "hold")) && (
        <AutoFix video={video} act={act} />
      )}
    </>
  );
}

/** One click: Studio repairs what it can by itself and queues the held work again. */
function AutoFix({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  return (
    <div className="actions">
      <Button
        type="button"
        disabled={act.busy}
        onClick={() =>
          void act.run(() =>
            unwrap(
              api.POST("/v1/owner/studio/videos/{video_id}/autofix", {
                params: { path: { video_id: video.video_id } },
              }),
            ),
          )
        }
      >
        {translate("Perbaiki otomatis")}
      </Button>
    </div>
  );
}

function Repackage({ video, act }: { video: Detail; act: ReturnType<typeof useAct> }) {
  return (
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
        {translate("Susun paket ulang")}
      </Button>
    </div>
  );
}

const TTS_SOURCE = {
  render: "dipakai render terakhir",
  workflow: "pengaturan task suara di alur produksi",
  setting: "pengaturan Produksi; dipakai paket berikutnya",
} as const;

/**
 * Why this backend drew the Video. ``auto`` means the worker picked the first backend that draws
 * the bundle; anything else is the worker's own gap name, shown as it came.
 */
const RENDERER_REASON: Record<string, string> = {
  auto: "Auto: renderer pertama yang bisa menggambar kebutuhan video ini",
  clips: "Remotion karena klip: HyperFrames tidak menggambar klip video",
  size: "Remotion karena ukuran: HyperFrames hanya 1080x1920",
  scale: "Remotion karena skala: HyperFrames hanya skala penuh",
  unavailable: "Remotion (diminta HyperFrames, tidak tersedia di worker)",
};

/** The voice, renderer, and picture model that make the Video, and where each fact comes from. */
function Made({ videoId }: { videoId: string }) {
  const info = useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/studio/videos/{video_id}/production-info", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
    false,
  );
  return (
    <Loaded resource={info} what={translate("info produksi")}>
      {({ workflow_key, tts, renderer, image_models, voice_setting, renderer_alternatives = [], cast = [] }) => (
        <dl className="facts">
          <dt>{translate("Alur produksi")}</dt>
          <dd translate="no">{workflow_key ?? translate("Belum diatur (intake.render_workflow_key kosong)")}</dd>
          <dt>{translate("Suara (TTS)")}</dt>
          <dd>
            {tts ? (
              <>
                <span translate="no">
                  {[tts.engine, tts.model, tts.voice ?? (tts.nfe ? `nfe ${tts.nfe}` : null)].filter(Boolean).join(" · ")}
                </span>{" "}
                <small className="muted">({translate(TTS_SOURCE[tts.source])})</small>
              </>
            ) : (
              translate("Tidak tercatat: alur produksi ini tidak punya task suara.")
            )}
            {voice_setting === "incomplete" && (
              <small className="block text-warn">
                {translate("Suara di Pengaturan, Suara belum lengkap (Libra butuh suara), jadi belum dipakai.")}
              </small>
            )}
            {voice_setting === "invalid" && (
              <small className="block text-warn">
                {translate(
                  "Suara di Pengaturan, Suara berisi nilai yang tidak valid (mesin atau model), jadi belum dipakai. Pilih ulang di sana.",
                )}
              </small>
            )}
          </dd>
          <dt>{translate("Renderer")}</dt>
          <dd>
            {renderer ? (
              <>
                <span translate="no">{renderer.name}</span>{" "}
                <small className="muted">
                  (
                  {renderer.source === "render"
                    ? translate("dipakai render terakhir")
                    : translate("diminta paket; belum dirender")}
                  )
                </small>
                {renderer.requested && renderer.requested !== renderer.name && (
                  <small className="muted block">
                    {translate("diminta")} <span translate="no">{renderer.requested}</span>
                  </small>
                )}
                {renderer.reason && (
                  <small className="block">
                    {RENDERER_REASON[renderer.reason] ? (
                      translate(RENDERER_REASON[renderer.reason])
                    ) : (
                      <span translate="no">{renderer.reason}</span>
                    )}
                  </small>
                )}
                {renderer_alternatives.some((name) => name !== renderer.name) && (
                  <small className="muted block">
                    {translate("Alternatif tersedia:")}{" "}
                    <span translate="no">
                      {renderer_alternatives.filter((name) => name !== renderer.name).join(", ")}
                    </span>
                  </small>
                )}
              </>
            ) : (
              translate("Belum diketahui: paket render belum disusun.")
            )}
          </dd>
          {cast.length > 0 && (
            <>
              <dt>{translate("Karakter")}</dt>
              <dd>
                <ul className="m-0 list-none p-0">
                  {cast.map((member) => (
                    <li key={member.id}>
                      <span translate="no">{member.id}</span>:{" "}
                      {member.asset ? (
                        <span translate="no">
                          {member.asset} v{member.version}
                        </span>
                      ) : (
                        translate("figur sederhana")
                      )}
                      {member.reason && <small className="muted block">{humanoidReason(member.reason)}</small>}
                    </li>
                  ))}
                </ul>
                <a href="#/visual-assets/characters">{translate("Ganti model karakter")}</a>
              </dd>
            </>
          )}
          <dt>{translate("Model gambar AI")}</dt>
          <dd>
            {image_models.length ? (
              <span translate="no">{image_models.join(", ")}</span>
            ) : (
              translate("Tidak tercatat: belum ada gambar AI dengan model yang tercatat.")
            )}
          </dd>
        </dl>
      )}
    </Loaded>
  );
}

function Production({ video, reload }: { video: Detail; reload: () => void }) {
  const packages = (video.production?.packages ?? []) as { package_revision: string; status: string }[];
  const [shown, refresh] = useState(0);
  return (
    <>
      <Made key={shown} videoId={video.video_id} />
      {video.owner === "studio" && (
        <StudioDocuments
          videoId={video.video_id}
          onChanged={() => {
            refresh((n) => n + 1);
            reload();
          }}
        />
      )}
      {video.owner === "studio" && (
        <Corrections
          videoId={video.video_id}
          onChanged={() => {
            refresh((n) => n + 1);
            reload();
          }}
        />
      )}
      {video.owner === "studio" && (
        <VoiceChoice
          videoId={video.video_id}
          status={video.editorial_status}
          onChanged={() => {
            refresh((n) => n + 1);
            reload();
          }}
        />
      )}
      {packages.length === 0 ? (
        <p className="empty">{translate("Belum ada paket yang diterima Video Engines.")}</p>
      ) : (
        <Table
          caption={translate("Paket di Video Engines")}
          columns={[translate("Revisi paket"), translate("Status")]}
          empty=""
          rows={packages.map((item) => ({ key: item.package_revision, cells: [<Code key="r">{item.package_revision}</Code>, item.status] }))}
        />
      )}
      <p>
        <a href={`#/inventaris/video/${encodeURIComponent(video.video_id)}`}>{translate("Buka di Inventaris")}</a>
      </p>
    </>
  );
}

/** QC result, the publication decision, the upload and its link, and the published metadata. */
function Publish({ videoId, title }: { videoId: string; title: string }) {
  const inventory = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/videos/{video_id}", { params: { path: { video_id: videoId } } })), [videoId]),
    false,
  );
  const published = inventory.data?.video.final_publication_id;
  return (
    <>
      <Review videoId={videoId} studioTitle={title} />
      {published && <PublicationMetadata publicationId={published} />}
    </>
  );
}

const TABS = [
  ["ringkasan", "Ringkasan"],
  ["naskah", "Naskah"],
  ["storyboard", "Storyboard"],
  ["aset", "Aset"],
  ["visual", "Visual"],
  ["scene", "Scene"],
  ["suara", "Suara"],
  ["task", "Task"],
  ["produksi", "Produksi"],
  ["terbit", "Terbitkan"],
] as const;
type TabKey = (typeof TABS)[number][0];

const isTab = (value: string | null): value is TabKey => TABS.some(([key]) => key === value);

/** Four groups, so ten tabs read as four things to do instead of a wall (F06). */
const GROUPS: { label: string; keys: TabKey[] }[] = [
  { label: "Konten", keys: ["ringkasan", "naskah", "storyboard"] },
  { label: "Media", keys: ["aset", "visual", "scene", "suara"] },
  { label: "Proses", keys: ["task", "produksi"] },
  { label: "Penerbitan", keys: ["terbit"] },
];
const TAB_LABEL = Object.fromEntries(TABS) as Record<TabKey, string>;

type Mark = { count?: number; alert?: boolean; label?: string };

function Tabs({
  panels,
  open,
  setOpen,
  marks = {},
}: {
  panels: Record<TabKey, ReactNode>;
  open: TabKey;
  setOpen: (tab: TabKey) => void;
  marks?: Partial<Record<TabKey, Mark>>;
}) {
  const base = useId();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const order = GROUPS.flatMap((group) => group.keys);
  const move = (event: KeyboardEvent<HTMLButtonElement>, key: TabKey) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const index = order.indexOf(key);
    const next = order[(index + step + order.length) % order.length];
    setOpen(next);
    refs.current[next]?.focus();
  };
  return (
    <div className="tabs">
      <div role="tablist" aria-label={translate("Isi Video")} className="tab-strip">
        {GROUPS.map((group) => (
          <div key={group.label} role="presentation" className="tab-group">
            <span className="tab-group-label" aria-hidden="true">
              {translate(group.label)}
            </span>
            {group.keys.map((key) => {
              const mark = marks[key];
              return (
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
                  onKeyDown={(event) => move(event, key)}
                >
                  {translate(TAB_LABEL[key])}
                  {mark && (
                    <span
                      className={`tab-mark ${mark.alert ? "alert" : ""}`}
                      title={mark.label}
                      aria-label={mark.label}
                    >
                      {mark.alert ? <span aria-hidden="true">●</span> : null}
                      {mark.count !== undefined && mark.count > 0 ? <span>{mark.count}</span> : null}
                      {mark.alert && mark.count === undefined ? <span className="visually-hidden">{mark.label}</span> : null}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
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
  const [query, setQuery] = useHashQuery();
  const asked = query.get("tab");
  // The tab lives in the address, so a reload, a shared link, and the Back button keep it (F05).
  const open: TabKey = isTab(asked) ? asked : "ringkasan";
  const setOpen = (key: TabKey) => setQuery({ tab: key === "ringkasan" ? undefined : key });
  const step = nextStep(fromStudio(video));
  const abandonable = video.owner === "studio" && !["rejected", "superseded"].includes(video.editorial_status);
  const has = (action: Action) => step.actions.includes(action);
  const go = (tab: TabKey, label: string) => (
    <Button type="button" variant="outline" onClick={() => setOpen(tab)}>
      {translate(label)}
    </Button>
  );
  const tasks = video.tasks ?? [];
  const assets = video.assets ?? [];
  const visualWait = video.visual_wait ?? [];
  const heldTasks = tasks.filter((task) => ["HOLD", "FAILED"].includes(task.status)).length;
  const marks: Partial<Record<TabKey, Mark>> = {
    naskah:
      has("approve_script")
        ? { alert: true, label: translate("Menunggu keputusan Anda") }
        : undefined,
    aset: assets.length > 0 ? { count: assets.length, label: translate("{count} aset", { count: assets.length }) } : undefined,
    visual:
      visualWait.length > 0 || (has("open_visuals") && step.waiting === "owner")
        ? {
            alert: true,
            count: visualWait.length > 0 ? visualWait.length : undefined,
            label: translate("Aset visual menunggu"),
          }
        : undefined,
    task:
      heldTasks > 0 || has("open_tasks") || has("retry_task")
        ? {
            alert: true,
            count: heldTasks > 0 ? heldTasks : undefined,
            label: heldTasks > 0 ? translate("{count} task perlu tindakan", { count: heldTasks }) : translate("Ada task perlu tindakan"),
          }
        : tasks.length > 0
          ? { count: tasks.length, label: translate("{count} task", { count: tasks.length }) }
          : undefined,
    produksi:
      has("open_documents") || has("open_corrections")
        ? { alert: true, label: translate("Menunggu keputusan Anda") }
        : undefined,
    terbit: has("open_publish") && step.waiting === "owner" ? { alert: true, label: translate("Menunggu keputusan Anda") } : undefined,
  };
  return (
    <div className="panel">
      <header>
        <h2>{video.title}</h2>
        <p>
          <span className={`badge ${editorialTone(video.editorial_status)}`}>{editorialLabel(video.editorial_status)}</span>{" "}
          {video.shadow && <span className="badge warn">{translate("Shadow")}</span>} <Code>{video.video_id}</Code>
        </p>
      </header>
      {video.shadow && (
        <p className="panel" role="note">
          <strong>{translate("Video shadow, hanya untuk perbandingan dengan scheduler lama.")}</strong>{" "}
          {translate(
            "Video ini dibuat oleh jadwal uji dan berhenti di persetujuan naskah, jadi tidak dikirim atau diterbitkan. Tekan",
          )}{" "}
          &ldquo;{translate("Jadikan video nyata")}&rdquo;{" "}
          {translate("bila Anda ingin memproduksinya; setelah itu naskahnya bisa disetujui seperti Video lain.")}
        </p>
      )}
      {act.error && <Failure error={act.error} />}
      {video.progress && <StageSteps progress={video.progress} />}
      <NextStepPanel videoId={video.video_id} step={step}>
        {has("refresh") && (
          <Button type="button" variant="outline" onClick={reload}>
            {translate("Muat ulang status")}
          </Button>
        )}
        {has("promote") && (
          <div className="actions">
            <Button
              type="button"
              disabled={act.busy}
              onClick={() =>
                void act.run(() =>
                  unwrap(
                    api.POST("/v1/owner/studio/videos/{video_id}/promote", {
                      params: { path: { video_id: video.video_id } },
                    }),
                  ),
                )
              }
            >
              {translate("Jadikan video nyata")}
            </Button>
          </div>
        )}
        {has("approve_script") && <ScriptGate video={video} act={act} />}
        {has("request_changes") && !has("approve_script") && <ScriptGate video={video} act={act} changesOnly />}
        {has("approve_handoff") && <HandoffGate video={video} act={act} />}
        {has("open_production_settings") && (
          <Button asChild variant="outline" className="no-underline">
            <a href="#/pengaturan/video">{translate("Buka Pengaturan Video")}</a>
          </Button>
        )}
        {step.link && (
          <Button asChild variant="outline" className="no-underline">
            <a href={step.link.href}>{step.link.label}</a>
          </Button>
        )}
        {has("open_corrections") && go("produksi", "Buka gaya dan tujuan")}
        {has("open_documents") && go("produksi", "Buka berkas editorial")}
        {has("open_publication_settings") && (
          <Button asChild variant="outline" className="no-underline">
            <a href="#/pengaturan/penerbitan">{translate("Buka Pengaturan Penerbitan")}</a>
          </Button>
        )}
        {has("repackage") && <Repackage video={video} act={act} />}
        {(has("open_tasks") || has("retry_task") || has("open_publish") || has("open_job") || has("open_visuals")) && (
          <div className="actions">
            {has("open_visuals") && go("visual", "Buka tab Visual")}
            {(has("open_tasks") || has("retry_task")) && go("task", "Buka tab Task")}
            {has("open_publish") && go("terbit", "Buka tab Terbitkan")}
            {has("open_job") && (
              <Button asChild variant="outline" className="no-underline">
                <a href={`#/inventaris/video/${encodeURIComponent(video.video_id)}`}>{translate("Lihat job di Inventaris")}</a>
              </Button>
            )}
          </div>
        )}
      </NextStepPanel>
      <Tabs
        open={open}
        setOpen={setOpen}
        marks={marks}
        panels={{
          ringkasan: <Summary video={video} reload={reload} />,
          naskah: <Script video={video} />,
          storyboard: <Storyboard video={video} />,
          aset: <Assets video={video} />,
          visual: <StudioVisuals videoId={video.video_id} />,
          scene: <Scenes videoId={video.video_id} reloadVideo={reload} />,
          suara: <Audio video={video} reloadVideo={reload} />,
          task: <Tasks video={video} act={act} />,
          produksi: <Production video={video} reload={reload} />,
          terbit: <Publish videoId={video.video_id} title={video.title} />,
        }}
      />
      {abandonable && (
        <div className="actions">
          <Confirm
            label={translate("Hentikan Video ini")}
            question={
              video.editorial_status === "approved_for_handoff"
                ? translate("Tolak penerbitan Video ini? Tidak ada yang diterbitkan dan tidak ada data yang dihapus.")
                : translate("Hentikan dan tutup Video ini? Task yang antre dibatalkan.")
            }
            confirmLabel={translate("Ya, hentikan")}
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
    <Loaded resource={video} what={translate("Video")}>
      {(data) => <Body video={data} reload={video.reload} />}
    </Loaded>
  );
}
