import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { translate } from "../i18n";
import { Icon } from "../icons";
import { Code, Failure, Panel } from "../parts";
import { when } from "../format";
import { SETTINGS_FORM, SettingField } from "../views/Configuration";
import { gateText, useOnce, type Status } from "./api";
import { Facts, VaBadge } from "./parts";
import { useLeaveGuard, type Resource } from "../hooks";

/** The managed settings this page edits; the general settings page leaves them out. */
export const LIMITS_GROUP = "Visual: Batas";

/** The values set by the server's own configuration, with the words shown for each. */
const FIXED_LIMITS: Record<string, string> = {
  jobs_interval_seconds: "Jarak antar putaran koordinator (detik)",
  job_max_attempts: "Percobaan sebelum sebuah job dinyatakan gagal",
  preview_concurrency: "Pratinjau yang berjalan bersamaan",
  preview_fps: "Bingkai per detik pratinjau",
};

/** The limits the owner may change, saved together. */
function Limits({ onSaved }: { onSaved: () => void }) {
  const managed = useOnce(useCallback(() => unwrap(api.GET("/v1/owner/managed-settings")), []));
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, Error>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const items = (managed.data ?? []).filter((item) => item.group === LIMITS_GROUP);
  const valueOf = (item: Schemas["ManagedSetting"]) => drafts[item.key] ?? item.stored ?? "";
  const changed = items.filter((item) => valueOf(item).trim() !== (item.stored ?? ""));
  const unsaved = changed.length > 0;
  const allowLeaving = useCallback(
    () => window.confirm(translate("Ada perubahan yang belum disimpan. Tinggalkan tanpa menyimpan?")),
    [],
  );
  useLeaveGuard(unsaved ? allowLeaving : undefined);

  async function write(changes: [string, string | null][]) {
    setBusy(true);
    setSaved(false);
    const refused: Record<string, Error> = {};
    for (const [key, value] of changes) {
      try {
        const path = { key };
        await unwrap(api.PUT("/v1/owner/managed-settings/{key}", { params: { path }, body: { value } }));
        setDrafts((old) => Object.fromEntries(Object.entries(old).filter(([name]) => name !== key)));
      } catch (caught) {
        refused[key] = caught as Error;
      }
    }
    setErrors(refused);
    setSaved(Object.keys(refused).length === 0);
    managed.reload();
    onSaved();
    setBusy(false);
  }

  return (
    <Panel
      icon="sliders"
      title={translate("Batas impor dan pratinjau")}
      note={translate("Berlaku untuk impor dan pratinjau berikutnya, tanpa memulai ulang server.")}
    >
      {managed.error && <Failure error={managed.error} onRetry={managed.reload} />}
      {!managed.data && !managed.error && (
        <p className="loading" role="status">
          {translate("Memuat batas…")}
        </p>
      )}
      {items.length > 0 && (
        <form
          id={SETTINGS_FORM}
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy && unsaved) void write(changed.map((item) => [item.key, valueOf(item).trim() || null]));
          }}
        >
          <div className="grid gap-x-5 md:grid-cols-2">
            {items.map((item) => (
              <SettingField
                key={item.key}
                item={item}
                value={valueOf(item)}
                fixed={item.allowed_values ? { values: item.allowed_values } : undefined}
                busy={busy}
                error={errors[item.key]}
                onChange={(value) => {
                  setSaved(false);
                  setDrafts((old) => ({ ...old, [item.key]: value }));
                }}
                useServerValue={() => void write([[item.key, null]])}
              />
            ))}
          </div>
          <div className="mt-3 flex flex-wrap items-center justify-end gap-3">
            <p className="m-0 mr-auto text-sm max-sm:basis-full" role="status">
              {busy
                ? translate("Menyimpan…")
                : unsaved
                  ? translate("{count} perubahan belum disimpan", { count: changed.length })
                  : saved
                    ? translate("Tersimpan.")
                    : translate("Belum ada perubahan")}
            </p>
            <Button type="submit" className="max-sm:flex-1" disabled={busy || !unsaved}>
              <Icon name="save" size={16} /> {translate("Simpan perubahan")}
            </Button>
          </div>
        </form>
      )}
    </Panel>
  );
}

/** What the owner may change first, then the state of the coordinator behind it. */
export function Settings({ status }: { status: Resource<Status> }) {
  return (
    <div className="grid gap-3">
      <Limits onSaved={status.reload} />

      <Panel
        icon="gear"
        title={translate("Koordinator")}
        note={translate("Diatur oleh konfigurasi server; di sini hanya ditampilkan.")}
      >
        {status.error && <Failure error={status.error} onRetry={status.reload} />}
        {!status.data && !status.error && (
          <p className="loading" role="status">
            {translate("Memuat batas…")}
          </p>
        )}
        {status.data && (
            <Facts
              rows={[
                [translate("Status"), status.data.enabled ? translate("aktif") : translate("nonaktif")],
                [
                  translate("Gerbang resource"),
                  <VaBadge
                    key="gate"
                    label={gateText(status.data.gate)[0]}
                    tone={gateText(status.data.gate)[1]}
                  />,
                ],
                [translate("Jadwal terdaftar"), String(status.data.schedules)],
                ...Object.entries(FIXED_LIMITS)
                  .filter(([key]) => status.data?.limits[key] !== undefined)
                  .map(([key, label]): [string, string] => [
                    translate(label),
                    String(status.data?.limits[key]),
                  ]),
              ]}
            />
        )}
      </Panel>

      <Panel
        icon="server"
        title={translate("Gerbang resource")}
        note={translate(
          "Gerbang membaca status yang dipublikasikan host, lalu memori dan ruang disk yang tersisa.",
        )}
      >
        {status.data ? (
          <Facts
            rows={[
              [
                translate("Status"),
                status.data.gate.ok
                  ? translate("boleh berjalan")
                  : String(status.data.gate.code ?? translate("ditahan")),
              ],
              [
                translate("Detail"),
                <Code key="detail">{JSON.stringify(status.data.gate.detail ?? {}, null, 1)}</Code>,
              ],
              [
                translate("Diperiksa"),
                status.data.gate.checked_at
                  ? when(String(status.data.gate.checked_at))
                  : translate("tidak dicatat"),
              ],
            ]}
          />
        ) : (
          <p className="muted">{translate("Belum ada jawaban dari API.")}</p>
        )}
      </Panel>

      <Panel
        icon="list"
        title={translate("Antrean saat ini")}
        note={translate("Angka ini ikut berubah saat koordinator bekerja.")}
      >
        {status.data ? (
          <Facts
            rows={[
              [translate("Menunggu"), String(status.data.queue.waiting)],
              [translate("Berjalan"), String(status.data.queue.running)],
              [translate("Gagal"), String(status.data.queue.failed)],
              [translate("Total job"), String(status.data.queue.jobs)],
              [translate("Item batch gagal"), String(status.data.counts.batch_items_failed)],
            ]}
          />
        ) : (
          <p className="muted">{translate("Belum ada jawaban dari API.")}</p>
        )}
      </Panel>
    </div>
  );
}
