import { useCallback } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { modeLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { SectionCard } from "./SectionCard";

type Schedule = Schemas["StudioScheduleView"];

/** What the schedule does with its next Video, in one sentence. */
function scheduleEffect(item: Schedule): string {
  if (item.shadow) {
    return "Shadow: video dari jadwal ini hanya untuk perbandingan, berhenti di persetujuan naskah, dan tidak pernah dikirim.";
  }
  if (item.stop_at === "publish") {
    return "Sungguhan: video berikutnya berjalan sampai upload privat tanpa persetujuan Anda. Membuatnya publik tetap keputusan Anda.";
  }
  return `Sungguhan, mode ${modeLabel(item.mode)}: video berikutnya berhenti di persetujuan Anda.`;
}

/** The activation question names exactly what changes for the next Video. */
function activateQuestion(item: Schedule): string {
  return item.mode === "automatic"
    ? "Nyalakan jadwal sungguhan: video berikutnya dari jadwal ini akan berjalan sampai upload privat tanpa persetujuan Anda. Lanjutkan?"
    : `Nyalakan jadwal sungguhan: video berikutnya dari jadwal ini dibuat dalam mode ${modeLabel(item.mode)} dan menunggu persetujuan Anda. Lanjutkan?`;
}

function Row({ item, reload }: { item: Schedule; reload: () => void }) {
  const { busy, error, run } = useAct(reload);
  const key = { params: { path: { key: item.schedule_key } } };
  return (
    <li className="grid gap-1 border-b py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong>{item.schedule_key}</strong>
        <code>{item.cron}</code>
        <span className="muted">
          {item.preset_key}, mode {modeLabel(item.mode)}
          {item.active ? "" : ", tidak aktif"}
        </span>
      </div>
      <p className="m-0">{scheduleEffect(item)}</p>
      <p className="muted m-0 text-sm">
        Berikutnya: {item.next_fire_at ? when(item.next_fire_at) : "belum dihitung"}
      </p>
      <div className="actions">
        {item.shadow ? (
          <Confirm
            label="Nyalakan jadwal sungguhan"
            question={activateQuestion(item)}
            confirmLabel="Nyalakan"
            disabled={busy}
            onConfirm={() =>
              void run(() => unwrap(api.POST("/v1/owner/studio/schedules/{key}/activate", key)))
            }
          />
        ) : (
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => void run(() => unwrap(api.POST("/v1/owner/studio/schedules/{key}/shadow", key)))}
          >
            Kembalikan ke shadow
          </Button>
        )}
        {!item.shadow && (
          <span className="muted">
            Membatalkan pencarian topik yang belum berjalan. Video yang sudah dibuat jadwal ini tetap berjalan sampai
            upload privat; hentikan sendiri dari halaman Video bila perlu.
          </span>
        )}
      </div>
      {error && <Failure error={error} />}
    </li>
  );
}

/** The owner's switch between a shadow schedule and a real one. */
export function StudioSchedules() {
  const schedules = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/schedules")).then((r) => r.items), []),
    false,
  );
  return (
    <SectionCard
      icon="clock"
      title="Jadwal Studio"
      note="Jadwal shadow tidak pernah mengirim video. Jadwal sungguhan dalam mode Otomatis mengunggah video sebagai privat tanpa persetujuan; video tidak pernah dibuat publik tanpa Anda."
    >
      <Loaded resource={schedules} what="jadwal">
        {(items) =>
          items.length === 0 ? (
            <p className="empty">Belum ada jadwal. Jadwal dibuat dengan perintah schedule set.</p>
          ) : (
            <ul className="m-0 list-none p-0">
              {items.map((item) => (
                <Row key={item.schedule_key} item={item} reload={schedules.reload} />
              ))}
            </ul>
          )
        }
      </Loaded>
    </SectionCard>
  );
}
