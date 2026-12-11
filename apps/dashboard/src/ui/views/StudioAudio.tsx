import { useCallback, useId, useState } from "react";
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
