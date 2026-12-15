import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, csrf, unwrap, ApiError, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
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
      alt={`${what} untuk scene ${scene.scene_id}: ${fileName(picture.path)}`}
      loading="lazy"
      width={96}
      height={96}
    />
  );
}

function SceneCard({
  videoId,
  scene,
  editable,
  act,
  selected,
  select,
}: {
  videoId: string;
  scene: Scene;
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
        Scene <Code>{scene.scene_id}</Code>
        {scene.strategy && <span className="badge"> {STRATEGY[scene.strategy] ?? scene.strategy}</span>}
        {scene.task_open && <span className="badge"> Sedang dibuat ulang</span>}
      </h3>
      <p>{scene.visual_brief ?? "Belum ada brief visual."}</p>
      <h4>Dipakai</h4>
      <ul className="pictures">
        {scene.current.length === 0 && <li>Belum ada gambar.</li>}
        {scene.current.map((picture) => (
          <li key={picture.id}>
            <button type="button" className="thumb-button" aria-pressed={selected?.id === picture.id} onClick={() => select(scene, picture)}>
              <Thumb picture={picture} scene={scene} what="Gambar yang dipakai" />
              <span>{fileName(picture.path)}</span>
            </button>
            {picture.locked && <span className="badge">Terkunci</span>}
            {picture.stale_upstream && <span className="badge warn">Brief berubah sejak dikunci</span>}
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
                {picture.locked ? "Buka kunci" : "Kunci"}
              </Button>
            )}
          </li>
        ))}
      </ul>
      <h4>Pilihan lain</h4>
      <ul className="pictures">
        {scene.candidates.length === 0 && <li>Belum ada pilihan lain.</li>}
        {scene.candidates.map((picture) => (
          <li key={picture.id}>
            <button type="button" className="thumb-button" aria-pressed={selected?.id === picture.id} onClick={() => select(scene, picture)}>
              <Thumb picture={picture} scene={scene} what="Pilihan gambar" />
              <span>{fileName(picture.path)}</span>
            </button>
            {editable && (
              <Confirm
                label="Pilih"
                question="Ganti gambar scene ini dengan pilihan ini? Paket disusun ulang bila Video sudah disetujui."
                confirmLabel="Ya, ganti"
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
          <label htmlFor={noteId}>Catatan untuk pembuatan ulang (boleh kosong)</label>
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
            Buat ulang pilihan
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
            Buat ulang gambar dengan AI
          </Button>
          <label htmlFor={fileId}>Unggah gambar (PNG, JPEG, atau WebP, paling besar 15 MB)</label>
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
              <summary>Ilustrasi konseptual dari Sculta</summary>
              <label htmlFor={`${fileId}-model`}>Sumber Sculta-Pipe (.sculta)</label>
              <input id={`${fileId}-model`} type="file" accept=".sculta" disabled={act.busy}
                onChange={(event) => setModel(event.target.files?.[0])} />
              {model && (
                <Button type="button" variant="outline" disabled={act.busy}
                  onClick={() => void act.run(() => sendImage(videoId, scene.scene_id,
                    new File([model], model.name, {type: "text/x-sculta"}), single.id))}>
                  {act.error ? "Coba lagi dengan Sculta" : "Buat pilihan dengan Sculta"}
                </Button>
              )}
              <p>Gambar saat ini tetap dipakai sampai Anda memilih penggantinya.</p>
            </details>
          )}
          {scene.current.length > 1 && <p>Scene ini punya beberapa gambar; pembuatan ulang dan unggahan perlu satu gambar saja.</p>}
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
    <Loaded resource={scenes} what="scene">
      {(list) => (
        <div className="scene-layout">
          <div>
            {act.error && <Failure error={act.error} />}
            {list.owner !== "studio" && (
              <p role="status">Video ini diedit di Git. Adopsi dulu di Studio sebelum mengganti gambarnya.</p>
            )}
            {list.scenes.length === 0 ? (
              <p>Belum ada scene.</p>
            ) : (
              <ol className="scenes">
                {list.scenes.map((scene) => (
                  <SceneCard
                    key={scene.scene_id}
                    videoId={videoId}
                    scene={scene}
                    editable={list.owner === "studio"}
                    act={act}
                    selected={chosen?.picture}
                    select={(s, p) => setChosen({ scene: s, picture: p })}
                  />
                ))}
              </ol>
            )}
          </div>
          <aside aria-label="Rincian gambar" aria-live="polite" className="scene-panel">
            {chosen ? (
              <>
                <h3>Scene {chosen.scene.scene_id}</h3>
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
              <p>Pilih sebuah gambar untuk melihat asal-usulnya.</p>
            )}
          </aside>
        </div>
      )}
    </Loaded>
  );
}
