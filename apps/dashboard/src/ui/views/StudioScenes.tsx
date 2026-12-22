import { NativeSelect } from "@/components/ui/native-select";
import { lazy, Suspense, useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, csrf, unwrap, ApiError, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { useAct } from "../useAct";

type Scene = Schemas["SceneView"];
type Picture = Schemas["AssetView"];

const STRATEGY: Record<string, string> = {
  footage_evidence: "Rekaman bukti",
  footage_illustrative: "Rekaman ilustrasi",
  archival_image: "Gambar arsip",
  animation_scientific: "Animasi ilmiah",
  animation_explanatory: "Animasi penjelas",
  data_viz: "Visualisasi data",
  motion_graphic: "Grafik gerak",
  still_image: "Gambar diam",
};

const picturePath = (id: string) => `/api/v1/owner/studio/assets/${id}/content`;
const fileName = (path: string) => path.slice(path.lastIndexOf("/") + 1);

/** Sends the bytes of one image as the body; the API checks, re-encodes, and keeps it as an option. */
async function sendImage(videoId: string, sceneId: string, file: File, replaces?: string) {
  const query = replaces ? `?replaces=${encodeURIComponent(replaces)}` : "";
  const url = `/api/v1/owner/studio/videos/${encodeURIComponent(videoId)}/scenes/${encodeURIComponent(sceneId)}/upload${query}`;
  const response = await fetch(url, {
    method: "POST",
    body: file,
    credentials: "same-origin",
    headers: { "X-CSRF-Token": csrf(), "Content-Type": file.type || "application/octet-stream" },
  });
  if (response.ok) return;
  const body = (await response.json().catch(() => ({}))) as { error?: { code?: string; message?: string } };
  throw new ApiError(response.status, body.error?.code ?? "http.error", body.error?.message ?? `The API answered ${response.status}`);
}

function Thumb({ picture, scene, what }: { picture: Picture; scene: Scene; what: string }) {
  return (
    <img
      className="scene-thumb"
      src={picturePath(picture.id)}
      alt={translate("{what} untuk scene {scene}: {file}", {
        what: translate(what),
        scene: scene.scene_id,
        file: fileName(picture.path),
      })}
      loading="lazy"
      width={96}
      height={96}
    />
  );
}

type Parameter = { default: string | number; enum?: string[]; type: string; min?: number; max?: number };
type Templates = Record<string, { title: string; params: Record<string, Parameter>; model_count: number }>;
const ModelPreview = lazy(() => import("./ModelPreview"));
type Models = Record<string, { label: string; sha256: string; screen_credit?: string }>;

function SceneVisual({videoId, scene, current, templates, models, act}: {
  videoId: string; scene: Scene; current: Picture; templates: Templates; models: Models;
  act: ReturnType<typeof useAct>;
}) {
  const saved = scene.visual as {template: string; params: Record<string, string | number>; models: {sha256: string}[]} | undefined;
  const [template, setTemplate] = useState(saved?.template ?? "");
  const [params, setParams] = useState(saved?.params ?? {});
  const [digests, setDigests] = useState<string[]>(saved?.models.map(m => m.sha256) ?? []);
  const details = templates[template];
  const count = details?.model_count ?? 0;
  const [factual, setFactual] = useState(false);
  const [previewIndex, setPreviewIndex] = useState<number>();
  const needsCredit = digests.slice(0, count).some(sha => Boolean(models[sha]?.screen_credit));
  const path = {video_id: videoId, scene_id: scene.scene_id};
  return (
    <details>
      <summary>{translate("Visual 3D konseptual")}</summary>
      <fieldset disabled={act.busy || current.locked}>
        <label>{translate("Template")}
          <NativeSelect value={template} onChange={event => {
            setTemplate(event.target.value); setParams({}); setDigests([]); setPreviewIndex(undefined);
          }}>
            <option value="">{translate("Pakai gambar adegan")}</option>
            {Object.entries(templates).map(([id, entry]) => <option key={id} value={id}>{entry.title}</option>)}
          </NativeSelect>
        </label>
        {Object.entries(details?.params ?? {}).map(([name, rule]) => (
          <label key={name}>{name.replaceAll("_", " ")}
            {rule.enum ? (
              <NativeSelect value={params[name] ?? rule.default} onChange={event => setParams({...params, [name]: event.target.value})}>
                {rule.enum.map(option => <option key={option}>{option}</option>)}
              </NativeSelect>
            ) : (
              <input type="number" min={rule.min} max={rule.max} step={rule.type === "integer" ? 1 : "any"}
                value={params[name] ?? rule.default} onChange={event => {
                  const value = event.target.valueAsNumber;
                  if (Number.isFinite(value)) setParams({...params, [name]: value});
                }} />
            )}
          </label>
        ))}
        {count > 0 && (
          <label>{translate("Daftarkan model GLB atau glTF mandiri")}
            <input type="file" accept=".glb,.gltf" onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void act.run(() => sendImage(videoId, scene.scene_id,
                new File([file], file.name, {type: "model/gltf-binary"}), current.id));
            }} />
          </label>
        )}
        {Array.from({length: count}, (_, index) => (
          <div key={index}>
            <label>{translate("Model {number}", { number: index + 1 })}
            <NativeSelect value={digests[index] ?? ""} onChange={event => {
              const next = [...digests]; next[index] = event.target.value; setDigests(next);
            }}>
              <option value="">{translate("Pilih model")}</option>
              {Object.entries(models).map(([sha, model]) => <option key={sha} value={sha}>{model.label}</option>)}
            </NativeSelect>
            </label>
            {models[digests[index]] && (
              <Button type="button" variant="outline" aria-expanded={previewIndex === index}
                onClick={() => setPreviewIndex(previewIndex === index ? undefined : index)}>
                {previewIndex === index ? translate("Tutup pratinjau") : translate("Pratinjau model")}
              </Button>
            )}
            {previewIndex === index && models[digests[index]] && (
              <Suspense fallback={<p role="status">{translate("Memuat pratinjau…")}</p>}>
                <ModelPreview key={digests[index]} digest={digests[index]}
                  label={models[digests[index]].label}
                  url={`/api/v1/owner/studio/videos/${encodeURIComponent(videoId)}/models/${digests[index]}`} />
              </Suspense>
            )}
          </div>
        ))}
        {needsCredit && (
          <label>
            <input type="checkbox" checked={factual} onChange={event => setFactual(event.target.checked)} />
            {translate("Saya memakai Blue Marble untuk informasi faktual tanpa promosi. Kredit NASA tampil pada adegan.")}
          </label>
        )}
        <Button type="button" variant="outline" disabled={(needsCredit && !factual) || Array.from({length: count}, (_, i) => digests[i]).some(sha => !sha || !(sha in models))}
          onClick={() => void act.run(() => unwrap(api.POST("/v1/owner/studio/videos/{video_id}/scenes/{scene_id}/visual", {
            params: {path}, body: {asset_id: current.id, template: template || null, params, models: digests.slice(0, count), factual_use_confirmed: factual},
          })))}>
          {translate("Simpan visual")}
        </Button>
      </fieldset>
      {current.locked && <p>{translate("Buka kunci gambar adegan untuk mengubah visual.")}</p>}
    </details>
  );
}

function SceneCard({
  videoId,
  scene,
  editable,
  act,
  selected,
  select, templates, models,
}: {
  videoId: string;
  scene: Scene;
  templates: Templates;
  models: Models;
  editable: boolean;
  act: ReturnType<typeof useAct>;
  selected: Picture | undefined;
  select: (scene: Scene, picture: Picture) => void;
}) {
  const [notes, setNotes] = useState("");
  const [model, setModel] = useState<File>();
  const noteId = useId();
  const fileId = useId();
  const single = scene.current.length === 1 ? scene.current[0] : undefined;
  const params = { path: { video_id: videoId, scene_id: scene.scene_id } };
  return (
    <li className="scene" aria-labelledby={`${fileId}-h`}>
      <h3 id={`${fileId}-h`}>
        {translate("Scene")} <Code>{scene.scene_id}</Code>
        {scene.strategy && <span className="badge"> {translate(STRATEGY[scene.strategy] ?? scene.strategy)}</span>}
        {scene.task_open && <span className="badge"> {translate("Sedang dibuat ulang")}</span>}
      </h3>
      <p>{scene.visual_brief ?? translate("Belum ada brief visual.")}</p>
      <h4>{translate("Dipakai")}</h4>
      <ul className="pictures">
        {scene.current.length === 0 && <li>{translate("Belum ada gambar.")}</li>}
        {scene.current.map((picture) => (
          <li key={picture.id}>
            <button type="button" className="thumb-button" aria-pressed={selected?.id === picture.id} onClick={() => select(scene, picture)}>
              <Thumb picture={picture} scene={scene} what={translate("Gambar yang dipakai")} />
              <span>{fileName(picture.path)}</span>
            </button>
            {picture.locked && <span className="badge">{translate("Terkunci")}</span>}
            {picture.stale_upstream && <span className="badge warn">{translate("Brief berubah sejak dikunci")}</span>}
            {editable && (
              <Button
                variant="outline"
                type="button"
                disabled={act.busy}
                onClick={() =>
                  void act.run(() =>
                    unwrap(
                      api.POST("/v1/owner/studio/assets/{asset_id}/lock", {
                        params: { path: { asset_id: picture.id } },
                        body: { locked: !picture.locked },
                      }),
                    ),
                  )
                }
              >
                {picture.locked ? translate("Buka kunci") : translate("Kunci")}
              </Button>
            )}
          </li>
        ))}
      </ul>
      <h4>{translate("Pilihan lain")}</h4>
      <ul className="pictures">
        {scene.candidates.length === 0 && <li>{translate("Belum ada pilihan lain.")}</li>}
        {scene.candidates.map((picture) => (
          <li key={picture.id}>
            <button type="button" className="thumb-button" aria-pressed={selected?.id === picture.id} onClick={() => select(scene, picture)}>
              <Thumb picture={picture} scene={scene} what="Pilihan gambar" />
              <span>{fileName(picture.path)}</span>
            </button>
            {editable && (
              <Confirm
                label={translate("Pilih")}
                question={translate("Ganti gambar scene ini dengan pilihan ini? Paket disusun ulang bila Video sudah disetujui.")}
                confirmLabel={translate("Ya, ganti")}
                disabled={act.busy}
                onConfirm={() =>
                  void act.run(() => unwrap(api.POST("/v1/owner/studio/videos/{video_id}/scenes/{scene_id}/choose", { params, body: { asset_id: picture.id } })))
                }
              />
            )}
          </li>
        ))}
      </ul>
      {editable && (
        <div className="scene-actions">
          <label htmlFor={noteId}>{translate("Catatan untuk pembuatan ulang (boleh kosong)")}</label>
          <Textarea id={noteId} rows={2} maxLength={2000} value={notes} onChange={(event) => setNotes(event.target.value)} />
          <Button
            type="button"
            variant="outline"
            disabled={act.busy || scene.task_open || scene.current.length === 0}
            onClick={() =>
              void act.run(() =>
                unwrap(api.POST("/v1/owner/studio/videos/{video_id}/scenes/{scene_id}/regenerate", { params, body: { notes: notes.trim() || null, asset_id: single?.id ?? null } })),
              )
            }
          >
            {translate("Buat ulang pilihan")}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={act.busy || scene.task_open || scene.current.length === 0}
            onClick={() =>
              void act.run(() =>
                unwrap(api.POST("/v1/owner/studio/videos/{video_id}/scenes/{scene_id}/regenerate", { params, body: { notes: notes.trim() || null, asset_id: single?.id ?? null, generator: "ai" } })),
              )
            }
          >
            {translate("Buat ulang gambar dengan AI")}
          </Button>
          <label htmlFor={fileId}>{translate("Unggah gambar (PNG, JPEG, atau WebP, paling besar 15 MB)")}</label>
          <input
            id={fileId}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            disabled={act.busy}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void act.run(() => sendImage(videoId, scene.scene_id, file, single?.id));
            }}
          />
          {single && (
            <details>
              <summary>{translate("Ilustrasi konseptual dari Sculta")}</summary>
              <label htmlFor={`${fileId}-model`}>{translate("Sumber Sculta-Pipe (.sculta)")}</label>
              <input id={`${fileId}-model`} type="file" accept=".sculta" disabled={act.busy}
                onChange={(event) => setModel(event.target.files?.[0])} />
              {model && (
                <Button type="button" variant="outline" disabled={act.busy}
                  onClick={() => void act.run(() => sendImage(videoId, scene.scene_id,
                    new File([model], model.name, {type: "text/x-sculta"}), single.id))}>
                  {act.error ? translate("Coba lagi dengan Sculta") : translate("Buat pilihan dengan Sculta")}
                </Button>
              )}
              <p>{translate("Gambar saat ini tetap dipakai sampai Anda memilih penggantinya.")}</p>
            </details>
          )}
          {single && Object.keys(templates).length > 0 && <SceneVisual videoId={videoId} scene={scene} current={single} templates={templates} models={models} act={act} />}
          {scene.current.length > 1 && <p>{translate("Scene ini punya beberapa gambar; pembuatan ulang dan unggahan perlu satu gambar saja.")}</p>}
        </div>
      )}
    </li>
  );
}

export function Scenes({ videoId, reloadVideo }: { videoId: string; reloadVideo: () => void }) {
  const scenes = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/scenes", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
  );
  const act = useAct(() => {
    scenes.reload();
    reloadVideo();
  });
  const [chosen, setChosen] = useState<{ scene: Scene; picture: Picture }>();
  return (
    <Loaded resource={scenes} what={translate("scene")}>
      {(list) => (
        <div className="scene-layout">
          <div>
            {act.error && <Failure error={act.error} />}
            {list.owner !== "studio" && (
              <p role="status">
                {translate("Video ini diedit di Git. Adopsi dulu di Studio sebelum mengganti gambarnya.")}
              </p>
            )}
            {list.scenes.length === 0 ? (
              <p>{translate("Belum ada scene.")}</p>
            ) : (
              <ol className="scenes">
                {list.scenes.map((scene) => (
                  <SceneCard
                    key={scene.scene_id}
                    videoId={videoId}
                    scene={scene}
                    templates={(list.templates ?? {}) as Templates}
                    models={(list.models ?? {}) as Models}
                    editable={list.owner === "studio"}
                    act={act}
                    selected={chosen?.picture}
                    select={(s, p) => setChosen({ scene: s, picture: p })}
                  />
                ))}
              </ol>
            )}
          </div>
          <aside aria-label={translate("Rincian gambar")} aria-live="polite" className="scene-panel">
            {chosen ? (
              <>
                <h3>{translate("Scene {id}", { id: chosen.scene.scene_id })}</h3>
                <p>{chosen.scene.narration}</p>
                <p>
                  <Code>{fileName(chosen.picture.path)}</Code> ({Math.round(chosen.picture.size_bytes / 1024)} KB)
                </p>
                <p>
                  SHA-256: <Code>{chosen.picture.sha256.slice(0, 16)}</Code>
                </p>
                <pre>{JSON.stringify(chosen.picture.provenance, null, 2)}</pre>
              </>
            ) : (
              <p>{translate("Pilih sebuah gambar untuk melihat asal-usulnya.")}</p>
            )}
          </aside>
        </div>
      )}
    </Loaded>
  );
}
