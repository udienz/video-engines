import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { useAct } from "../useAct";

const RECOVERY: Record<string, string> = {
  auto: "Studio dapat menyusunnya sendiri dari berkas lain.",
  owner: "Hanya Anda yang dapat memutuskan isinya.",
};

/**
 * The editorial documents this Video needs before its package can pass the gate.
 *
 * The list comes from the server: which file, what is wrong with it, and who supplies it. Writing
 * one here stores a new version, and a Video held only by these gaps is packaged again by itself
 * with the script, narration, and assets it already has.
 */
export function StudioDocuments({ videoId, onChanged }: { videoId: string; onChanged: () => void }) {
  const data = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/studio/videos/{video_id}/documents", { params: { path: { video_id: videoId } } })),
      [videoId],
    ),
    false,
  );
  const act = useAct(() => {
    data.reload();
    onChanged();
  });
  const [editing, setEditing] = useState<{ path: string; version: number | null }>();
  const [body, setBody] = useState("");
  const editor = useId();
  return (
    <Loaded resource={data} what={translate("berkas editorial")}>
      {(inventory) => {
        const gaps = inventory.items.filter((item) => item.problem);
        return (
          <div className="scene-actions">
            <h3>{translate("Berkas editorial")}</h3>
            {act.error && <Failure error={act.error} />}
            {gaps.length === 0 ? (
              <p className="muted">{translate("Semua berkas editorial yang dibutuhkan paket sudah ada.")}</p>
            ) : (
              <>
                <p>
                  {translate("{count} berkas belum lengkap. Paket tidak dapat lolos gerbang sebelum berkas ini benar.", {
                    count: gaps.length,
                  })}
                </p>
                <ul>
                  {gaps.map((item) => (
                    <li key={item.path}>
                      <code>{item.path}</code> — {item.label}: {item.problem}.{" "}
                      <small>{translate(RECOVERY[item.recovery] ?? RECOVERY.owner)}</small>{" "}
                      {item.recovery === "owner" && (
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() => {
                            setEditing({ path: item.path, version: item.version });
                            setBody("");
                          }}
                        >
                          {translate("Tulis")}
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              </>
            )}
            {editing && (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void act.run(async () => {
                    const result = await unwrap(
                      api.PUT("/v1/owner/studio/videos/{video_id}/document", {
                        params: { path: { video_id: videoId } },
                        body: {
                          path: editing.path,
                          expected_version: editing.version,
                          body,
                          reason: "melengkapi berkas editorial",
                        },
                      }),
                    );
                    setEditing(undefined);
                    return result;
                  });
                }}
              >
                <div className="field wide">
                  <label htmlFor={editor}>{editing.path}</label>
                  <Textarea id={editor} required rows={12} value={body} onChange={(event) => setBody(event.target.value)} />
                  <small className="muted">
                    {translate(
                      "Tersimpan sebagai versi baru. Bila paket hanya tertahan karena berkas ini, paket disusun ulang dengan naskah, suara, dan aset yang sudah ada.",
                    )}
                  </small>
                </div>
                <div className="actions">
                  <Button type="submit" disabled={act.busy || !body.trim()}>
                    {translate("Simpan berkas")}
                  </Button>
                  <Button type="button" variant="outline" onClick={() => setEditing(undefined)}>
                    {translate("Batal")}
                  </Button>
                </div>
              </form>
            )}
          </div>
        );
      }}
    </Loaded>
  );
}
