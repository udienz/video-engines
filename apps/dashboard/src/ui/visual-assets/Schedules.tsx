import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "../../api/client";

import { translate } from "../i18n";
import { Failure, Panel } from "../parts";
import { when } from "../format";
import { useAct } from "../useAct";
import { Confirm } from "../studioActions";
import { KIND_LABEL, kindLabel, useOnce, type Schedule } from "./api";
import { VaBadge } from "./parts";

function ScheduleRow({ item, changed }: { item: Schedule; changed: () => void }) {
  const { busy, error, run } = useAct(changed);
  const [cron, setCron] = useState(item.cron);
  return (
    <li className="grid gap-1">
      <div className="va-row">
        <strong>{item.name}</strong>
        <VaBadge label={item.enabled ? translate("Aktif") : translate("Nonaktif")} tone={item.enabled ? "good" : "plain"} />
        <span className="muted">{kindLabel(item.kind)}</span>
        <span className="spacer" />
        <span className="muted">
          {item.last_fired_at
            ? translate("terakhir {when}", { when: when(item.last_fired_at) })
            : translate("belum pernah jalan")}{" "}
          ·{" "}
          {item.next_fire_at
            ? translate("berikutnya {when}", { when: when(item.next_fire_at) })
            : translate("belum dijadwalkan")}
        </span>
      </div>
      <div className="va-row">
        <label className="flex flex-wrap items-center gap-2">
          <span>cron</span>
          <Input
            value={cron}
            maxLength={120}
            onChange={(event) => setCron(event.target.value)}
            aria-label={translate("cron untuk {name}", { name: item.name })}
            className="w-auto"
          />
        </label>
        <Button
          variant="outline"
          disabled={busy || !cron.trim() || cron === item.cron}
          onClick={() =>
            void run(() =>
              unwrap(
                api.PATCH("/v1/owner/visual-assets/work/schedules/{schedule_id}", {
                  params: { path: { schedule_id: item.id } },
                  body: { cron },
                }),
              ),
            )
          }
        >
          {translate("Simpan jadwal")}
        </Button>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void run(() =>
              unwrap(
                api.PATCH("/v1/owner/visual-assets/work/schedules/{schedule_id}", {
                  params: { path: { schedule_id: item.id } },
                  body: { enabled: !item.enabled },
                }),
              ),
            )
          }
        >
          {item.enabled ? translate("Nonaktifkan") : translate("Aktifkan")}
        </Button>
        <Confirm
          label={translate("Hapus jadwal")}
          question={translate("Hapus jadwal \"{name}\"? Job yang sudah dibuat tidak ikut dihapus.", {
            name: item.name,
          })}
          confirmLabel={translate("Hapus")}
          disabled={busy}
          onConfirm={() =>
            void run(() =>
              unwrap(
                api.DELETE("/v1/owner/visual-assets/work/schedules/{schedule_id}", {
                  params: { path: { schedule_id: item.id } },
                }),
              ),
            )
          }
        />
      </div>
      {error && <Failure error={error} onRetry={changed} />}
    </li>
  );
}

export function Schedules() {
  const ids = { name: useId(), cron: useId(), kind: useId(), enabled: useId() };
  const [name, setName] = useState("");
  const [cron, setCron] = useState("0 2 * * *");
  const [kind, setKind] = useState<"validate" | "preview" | "import">("validate");
  const [enabled, setEnabled] = useState(false);
  const [error, setError] = useState<Error>();
  const schedules = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/work/schedules")), []),
  );
  const { busy, error: actError, run } = useAct(schedules.reload);

  const valid = name.trim().length > 0 && cron.trim().length > 0;

  return (
    <div className="grid gap-3">
      <Panel
        icon="clock"
        title="Schedules"
        note={translate(
          "Jadwal memakai parser cron yang sama dengan Studio, di zona Asia/Jakarta. Satu jadwal tidak pernah fire dua kali untuk menit yang sama.",
        )}
      >
        <form
          className="va-form"
          onSubmit={(event) => {
            event.preventDefault();
            setError(undefined);
            void run(() =>
              unwrap(
                api.POST("/v1/owner/visual-assets/work/schedules", {
                  body: { name: name.trim(), cron: cron.trim(), kind, enabled },
                }),
              ),
            ).then(() => setName(""));
          }}
        >
          <label>
            <span>{translate("Nama")}</span>
            <Input id={ids.name} value={name} maxLength={80} required onChange={(event) => setName(event.target.value)} />
          </label>
          <label>
            <span>cron</span>
            <Input id={ids.cron} value={cron} maxLength={120} required onChange={(event) => setCron(event.target.value)} />
          </label>
          <label>
            <span>{translate("Jenis pekerjaan")}</span>
            <NativeSelect
              id={ids.kind}
              value={kind}
              onChange={(event) => setKind(event.target.value as "validate" | "preview" | "import")}
            >
              <option value="validate">{translate("Validasi versi terbaru")}</option>
              <option value="preview">{translate("Pratinjau versi terbaru")}</option>
              <option value="import">{translate(KIND_LABEL.import)}</option>
            </NativeSelect>
          </label>
          <label>
            <span>{translate("Aktif saat dibuat")}</span>
            <span className="flex items-center gap-2">
              <input
                id={ids.enabled}
                type="checkbox"
                checked={enabled}
                onChange={(event) => setEnabled(event.target.checked)}
              />
              <span>{enabled ? translate("Ya") : translate("Tidak")}</span>
            </span>
          </label>
          <div className="wide actions">
            <Button type="submit" disabled={busy || !valid}>
              {busy ? translate("Menyimpan…") : translate("Tambah jadwal")}
            </Button>
          </div>
        </form>
        {error && <Failure error={error} />}
        {actError && <Failure error={actError} />}
      </Panel>

      <Panel
        icon="list"
        title={translate("Jadwal terdaftar")}
        note={translate("Aktifkan hanya setelah jadwal diuji dengan cron yang masuk akal.")}
      >
        {schedules.error && <Failure error={schedules.error} onRetry={schedules.reload} />}
        {schedules.data && schedules.data.length === 0 && (
          <p className="empty">{translate("Belum ada jadwal. Tambahkan satu di atas.")}</p>
        )}
        {schedules.data && schedules.data.length > 0 && (
          <ul className="va-list">
            {schedules.data.map((item) => (
              <ScheduleRow key={item.id} item={item} changed={schedules.reload} />
            ))}
          </ul>
        )}
        {!schedules.data && !schedules.error && (
          <p className="loading" role="status">
            {translate("Memuat jadwal…")}
          </p>
        )}
      </Panel>
    </div>
  );
}
