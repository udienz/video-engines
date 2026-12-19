import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { useAct } from "../useAct";

const ENGINE_LABEL: Record<string, string> = {
  f5: "F5 (lama, tidak didukung)",
  libra: "Libra",
  piper: "Piper (lama, tidak didukung)",
};

/** Pick the voice of this Video and render it again with it; "Pakai pengaturan umum" clears the choice. */
export function VoiceChoice({
  videoId,
  status,
  onChanged,
}: {
  videoId: string;
  status: string;
  onChanged: () => void;
}) {
  const options = useResource(useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []), false);
  const info = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/production-info", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
    false,
  );
  const act = useAct(() => {
    info.reload();
    onChanged();
  });
  const engineId = useId();
  const voiceId = useId();
  const [engine, setEngine] = useState<string>();
  const [voice, setVoice] = useState<string>();
  const params = { path: { video_id: videoId } };
  return (
    <Loaded resource={options} what={translate("pilihan suara")}>
      {(list) => (
        <Loaded resource={info} what={translate("suara Video")}>
          {({ tts_override }) => {
            const current = engine ?? tts_override?.engine ?? "";
            const option = list.voice_engines.find((e) => e.engine === current);
            const chosenVoice = voice ?? tts_override?.voice ?? option?.voices[0] ?? "";
            return (
              <div className="scene-actions">
                <h3>{translate("Suara untuk Video ini")}</h3>
                {act.error && <Failure error={act.error} />}
                <p>
                  {tts_override
                    ? translate("Dipilih untuk Video ini: {engine} {voice}", {
                        engine: translate(ENGINE_LABEL[tts_override.engine ?? ""] ?? tts_override.engine ?? ""),
                        voice: tts_override.voice ?? "",
                      })
                    : translate("Belum dipilih: Video ini memakai pengaturan suara umum (Pengaturan, Produksi).")}
                </p>
                <label htmlFor={engineId}>{translate("Mesin suara")}</label>
                <NativeSelect id={engineId} value={current} onChange={(event) => { setEngine(event.target.value); setVoice(undefined); }}>
                  <option value="">{translate("Pakai pengaturan umum")}</option>
                  {list.voice_engines.map((e) => (
                    <option key={e.engine} value={e.engine}>
                      {translate(ENGINE_LABEL[e.engine] ?? e.engine)}
                    </option>
                  ))}
                </NativeSelect>
                {option && option.voices.length > 0 && (
                  <>
                    <label htmlFor={voiceId}>{translate("Suara")}</label>
                    <NativeSelect id={voiceId} value={chosenVoice} onChange={(event) => setVoice(event.target.value)}>
                      {option.voices.map((name) => (
                        <option key={name} value={name}>
                          {name}
                        </option>
                      ))}
                    </NativeSelect>
                  </>
                )}
                <div className="actions">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={act.busy}
                    onClick={() =>
                      void act.run(() =>
                        unwrap(
                          api.PUT("/v1/owner/studio/videos/{video_id}/tts-override", {
                            params,
                            body: option
                              ? { engine: "libra", model: option.model, voice: chosenVoice }
                              : { engine: null },
                          }),
                        ),
                      )
                    }
                  >
                    {translate("Simpan pilihan suara")}
                  </Button>
                  {(status === "approved" || status === "on_hold" || status === "approved_for_handoff") && (
                    <Confirm
                      label={translate("Render ulang dengan suara ini")}
                      question={translate("Suara dan render dijalankan lagi, lalu paket baru dikirim ke Video Engines. Lanjutkan?")}
                      confirmLabel={translate("Ya, render ulang")}
                      disabled={act.busy}
                      onConfirm={() =>
                        void act.run(() => unwrap(api.POST("/v1/owner/studio/videos/{video_id}/tasks", { params, body: { kind: "render" } })))
                      }
                    />
                  )}
                </div>
              </div>
            );
          }}
        </Loaded>
      )}
    </Loaded>
  );
}
