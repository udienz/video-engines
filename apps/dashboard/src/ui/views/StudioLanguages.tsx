import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { editorialLabel } from "../labels";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded, Table } from "../parts";
import { useAct } from "../useAct";

type Detail = Schemas["StudioVideoDetail"];

const LANGUAGES: [string, string][] = [
  ["en-US", "Inggris (en-US)"],
  ["id-ID", "Indonesia (id-ID)"],
  ["ms-MY", "Melayu (ms-MY)"],
  ["ar", "Arab (ar)"],
  ["es-ES", "Spanyol (es-ES)"],
  ["fr-FR", "Prancis (fr-FR)"],
  ["de-DE", "Jerman (de-DE)"],
  ["ja-JP", "Jepang (ja-JP)"],
];

/** The languages of this Video's Family, and a form to make another one without new pictures. */
export function Languages({ video, reloadVideo }: { video: Detail; reloadVideo: () => void }) {
  const list = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/languages", { params: { path: { video_id: video.video_id } } })),
      [video.video_id],
    ),
  );
  const act = useAct(() => {
    list.reload();
    reloadVideo();
  });
  const [language, setLanguage] = useState("");
  const id = useId();
  const taken = new Set((list.data?.videos ?? []).map((v) => v.language.split("-")[0]));
  const options = LANGUAGES.filter(([code]) => !taken.has(code.split("-")[0]));
  const ready = video.owner === "studio" && ["approved", "approved_for_handoff"].includes(video.editorial_status);
  return (
    <>
      <h3>{translate("Bahasa")}</h3>
      {act.error && <Failure error={act.error} />}
      <Loaded resource={list} what={translate("bahasa")}>
        {(data) => (
          <Table
            caption={translate("Bahasa dalam Family ini")}
            columns={[translate("Video"), translate("Bahasa"), translate("Status")]}
            empty={translate("Belum ada.")}
            rows={data.videos.map((v) => ({
              key: `${v.video_id}-${v.language}`,
              cells: [
                v.translating ? translate("Sedang diterjemahkan") : <a key="a" href={`#/studio/${encodeURIComponent(v.video_id)}`}>{v.video_id}</a>,
                v.language,
                v.translating ? translate("Menunggu runner") : editorialLabel(v.editorial_status),
              ],
            }))}
          />
        )}
      </Loaded>
      {ready ? (
        <form
          className="filter"
          onSubmit={(event) => {
            event.preventDefault();
            if (!language) return;
            void act.run(() =>
              unwrap(
                api.POST("/v1/owner/studio/videos/{video_id}/languages", {
                  params: { path: { video_id: video.video_id } },
                  body: { language },
                }),
              ).then(() => setLanguage("")),
            );
          }}
        >
          <label htmlFor={id}>{translate("Tambah bahasa")}</label>
          <NativeSelect id={id} value={language} onChange={(event) => setLanguage(event.target.value)}>
            <option value="">{translate("Pilih bahasa")}</option>
            {options.map(([code, label]) => (
              <option key={code} value={code}>
                {translate(label)}
              </option>
            ))}
          </NativeSelect>
          <Button type="submit" disabled={act.busy || !language}>
            {translate("Terjemahkan")}
          </Button>
          <small className="block muted">{translate("Gambar dipakai ulang; hanya naskah dan teks layar yang diterjemahkan.")}</small>
        </form>
      ) : (
        <p className="muted">
          {video.owner === "git"
            ? translate("Kelola bahasa di Video Editorial.")
            : translate("Bahasa baru bisa ditambah setelah Video disetujui.")}
        </p>
      )}
    </>
  );
}
