import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { styleLabel } from "../studioLabels";
import { Failure, Loaded } from "../parts";
import { useAct } from "../useAct";

const READINESS: Record<string, string> = {
  ready: "siap",
  disabled: "dimatikan",
  credential_missing: "belum punya kredensial",
  credential_rejected: "kredensial ditolak",
};

/**
 * The style and publishing targets of this Video, so a Video held for one of them continues with
 * the script, narration, and assets it already has instead of starting a new Video.
 *
 * Every choice comes from the server: the styles carry the availability of the current workers,
 * and a platform is offered only when this Video's brand has a destination for it.
 */
export function Corrections({ videoId, onChanged }: { videoId: string; onChanged: () => void }) {
  const data = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/corrections", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
    false,
  );
  const act = useAct(() => {
    data.reload();
    onChanged();
  });
  const styleId = useId();
  const [style, setStyle] = useState<string>();
  const [targets, setTargets] = useState<string[]>();
  const params = { path: { video_id: videoId } };
  return (
    <Loaded resource={data} what={translate("koreksi gaya dan tujuan")}>
      {(info) => {
        const chosenStyle = style ?? info.visual_style;
        const chosenTargets = targets ?? info.target_platforms;
        const styleChanged = style !== undefined && style !== info.visual_style;
        const targetsChanged =
          targets !== undefined && (!info.target_platforms_corrected || [...targets].sort().join(",") !== [...info.target_platforms].sort().join(","));
        const toggle = (platform: string) =>
          setTargets(
            chosenTargets.includes(platform)
              ? chosenTargets.filter((item) => item !== platform)
              : [...chosenTargets, platform],
          );
        return (
          <div className="scene-actions">
            <h3>{translate("Gaya dan tujuan Video ini")}</h3>
            {act.error && <Failure error={act.error} />}
            {!info.editable && <p className="muted">{translate(info.locked_because ?? "")}</p>}
            <label htmlFor={styleId}>{translate("Gaya visual")}</label>
            <NativeSelect
              id={styleId}
              value={chosenStyle}
              disabled={!info.editable}
              onChange={(event) => setStyle(event.target.value)}
            >
              {info.visual_styles.map((option) => (
                <option key={option.value} value={option.value} disabled={!option.available}>
                  {styleLabel(option.label)}
                </option>
              ))}
            </NativeSelect>
            <p className="muted">
              {info.visual_style_corrected
                ? translate("Gaya ini sudah dikoreksi untuk Video ini. Paket berikutnya memakai gaya ini.")
                : translate("Gaya dari permintaan pertama Video ini. Koreksi di sini agar paket berikutnya memakai gaya lain.")}
            </p>
            <fieldset disabled={!info.editable}>
              <legend>{translate("Tujuan publikasi")}</legend>
              {info.target_platforms_options.length === 0 ? (
                <p className="muted">
                  {translate("Brand Video ini belum punya tujuan. Lengkapi di Pengaturan, Penerbitan lebih dulu.")}
                </p>
              ) : (
                info.target_platforms_options.map((option) => (
                  <label key={option.destination} className="block">
                    <input
                      type="checkbox"
                      checked={chosenTargets.includes(option.platform)}
                      onChange={() => toggle(option.platform)}
                    />{" "}
                    {option.platform} · {option.label}{" "}
                    <small className={option.readiness === "ready" ? "muted" : "text-warn"}>
                      ({translate(READINESS[option.readiness] ?? option.readiness)})
                    </small>
                  </label>
                ))
              )}
              <Button type="button" variant="outline" onClick={() => setTargets([])}>
                {translate("Pilih tanpa tujuan")}
              </Button>
            </fieldset>
            <p className="muted">
              {info.target_platforms_corrected
                ? info.target_platforms.length
                  ? translate("Pilihan ini menggantikan tujuan di paket.")
                  : translate("Video ini diproses tanpa tujuan publikasi.")
                : translate("Tujuan berasal dari paket. Pilih di sini untuk menggantinya.")}
            </p>
            <div className="actions">
              <Button
                type="button"
                variant="outline"
                disabled={act.busy || !info.editable || !styleChanged}
                onClick={() => void act.run(() => unwrap(api.PUT("/v1/owner/studio/videos/{video_id}/visual-style", { params, body: { visual_style: chosenStyle } })))}
              >
                {translate("Simpan gaya")}
              </Button>
              {info.visual_style_corrected && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={act.busy || !info.editable}
                  onClick={() => {
                    setStyle(undefined);
                    void act.run(() => unwrap(api.PUT("/v1/owner/studio/videos/{video_id}/visual-style", { params, body: { visual_style: null } })));
                  }}
                >
                  {translate("Kembalikan gaya ke pilihan awal")}
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                disabled={act.busy || !info.editable || !targetsChanged}
                onClick={() => void act.run(() => unwrap(api.PUT("/v1/owner/studio/videos/{video_id}/target-platforms", { params, body: { target_platforms: chosenTargets } })))}
              >
                {translate("Simpan tujuan")}
              </Button>
              {info.target_platforms_corrected && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={act.busy || !info.editable}
                  onClick={() => {
                    setTargets(undefined);
                    void act.run(() => unwrap(api.PUT("/v1/owner/studio/videos/{video_id}/target-platforms", { params, body: { target_platforms: null } })));
                  }}
                >
                  {translate("Kembalikan tujuan ke paket")}
                </Button>
              )}
            </div>
          </div>
        );
      }}
    </Loaded>
  );
}
