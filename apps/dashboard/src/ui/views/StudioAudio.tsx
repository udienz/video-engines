import { useCallback, useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { Code, Failure, Loaded } from "../parts";
import { useAct } from "../useAct";
import { parseLines, toLines } from "../studioLexicon";

type Detail = Schemas["StudioVideoDetail"];
function VoiceProfile({ voice }: { voice: Detail["voice"] }) {
  if (!voice) return <p className="muted">Preset ini belum menetapkan profil suara; suara mengikuti workflow render.</p>;
  const v = voice as { engine: string; model: string; voice?: string; nfe?: number };
  return (
    <dl className="facts">
      <dt>Mesin</dt>
      <dd translate="no">{v.engine}</dd>
      <dt>Model</dt>
      <dd translate="no">{v.model}</dd>
      {v.voice && (
        <>
          <dt>Suara</dt>
          <dd translate="no">{v.voice}</dd>
        </>
      )}
      {v.nfe !== undefined && (
        <>
          <dt>Langkah difusi</dt>
          <dd>{v.nfe}</dd>
        </>
      )}
    </dl>
  );
}

/** Speaks a short text in the preset's voice, with the lexicon applied, and plays the result. */
function Preview({ video }: { video: Detail }) {
  const [text, setText] = useState("Halo, ini contoh suara untuk Video ini.");
  const [instance, setInstance] = useState<string>();
  const [status, setStatus] = useState<{ state: string; task_state: string; ready: boolean }>();
  const [error, setError] = useState<Error>();
  const id = useId();
  useEffect(() => {
    if (!instance || status?.ready || ["FAILED", "CANCELLED"].includes(status?.state ?? "")) return;
    const timer = window.setTimeout(() => {
      unwrap(api.GET("/v1/owner/studio/voice-previews/{instance_id}", { params: { path: { instance_id: instance } } }))
        .then(setStatus)
        .catch(setError);
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [instance, status]);
  if (!video.voice) return null;
  const working = Boolean(instance) && !status?.ready && !["FAILED", "CANCELLED"].includes(status?.state ?? "");
  return (
    <>
      <h3>Dengarkan suara</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          setError(undefined);
          setStatus(undefined);
          unwrap(
            api.POST("/v1/owner/studio/videos/{video_id}/voice-preview", {
              params: { path: { video_id: video.video_id } },
              body: { text },
            }),
          )
            .then((started) => setInstance(started.instance_id))
            .catch(setError);
        }}
      >
        <label htmlFor={id}>Teks contoh (paling banyak 300 huruf)</label>
        <Textarea id={id} rows={2} maxLength={300} value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" disabled={working || !text.trim()}>
          Dengarkan
        </Button>
      </form>
      {error && <Failure error={error} />}
      <div role="status" aria-live="polite">
        {working && <p>Menunggu mesin suara… ({status?.task_state ?? "mengantre"}). Perlu worker TTS yang aktif.</p>}
        {status && ["FAILED", "CANCELLED"].includes(status.state) && <p>Pratinjau gagal. Cek worker TTS di Operasi.</p>}
      </div>
      {instance && status?.ready && (
        <audio controls aria-label="Contoh suara" src={`/api/v1/owner/studio/voice-previews/${instance}/audio`} />
      )}
    </>
  );
}

/** The voice profile of the preset, and the pronunciation lexicon of the Family. */
export function Audio({ video, reloadVideo }: { video: Detail; reloadVideo: () => void }) {
  const lexicon = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/lexicon", { params: { path: { video_id: video.video_id } } })),
      [video.video_id],
    ),
  );
  const act = useAct(() => {
    lexicon.reload();
    reloadVideo();
  });
  const [draft, setDraft] = useState<string>();
  const [problem, setProblem] = useState<string>();
  const id = useId();
  return (
    <>
      <h3>Profil suara</h3>
      <VoiceProfile voice={video.voice} />
      <Preview video={video} />
      <h3>Kamus pengucapan</h3>
      <p>
        Mengubah cara suara membaca sebuah kata. Naskah, teks layar, dan judul tetap memakai ejaan aslinya. Mengubah kamus membuat
        suara dibuat ulang, gambar tidak. Video yang sudah disetujui disusun ulang otomatis.
      </p>
      {act.error && <Failure error={act.error} />}
      <Loaded resource={lexicon} what="kamus">
        {(data) => {
          const text = draft ?? toLines(data.entries);
          return (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                const parsed = parseLines(text);
                setProblem(parsed.error);
                if (parsed.error) return;
                void act.run(() =>
                  unwrap(
                    api.PUT("/v1/owner/studio/videos/{video_id}/lexicon", {
                      params: { path: { video_id: video.video_id } },
                      body: { entries: parsed.entries.map((e) => ({ from: e.from, to: e.to, case: e.case })) },
                    }),
                  ).then(() => setDraft(undefined)),
                );
              }}
            >
              <label htmlFor={id}>
                Satu kata per baris: <Code>kata = ucapan</Code>. Pakai <Code>==</Code> bila huruf besar-kecil harus sama.
              </label>
              <Textarea id={id} rows={8} value={text} aria-describedby={problem ? `${id}-e` : undefined} onChange={(e) => setDraft(e.target.value)} />
              {problem && (
                <p id={`${id}-e`} className="failure" role="alert">
                  {problem}
                </p>
              )}
              <div className="actions">
                <Button type="submit" disabled={act.busy || draft === undefined}>
                  Simpan kamus
                </Button>
                <small className="muted">Versi {data.version}</small>
              </div>
            </form>
          );
        }}
      </Loaded>
    </>
  );
}
