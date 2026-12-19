import { useCallback, useId } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { modeLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { SectionCard } from "./SectionCard";

type Schedule = Schemas["StudioScheduleView"];
type ProductionSkill = Schemas["ProductionSkillView"];

/** What the schedule does with its next Video, in one sentence. */
function scheduleEffect(item: Schedule): string {
  if (item.shadow) {
    return translate("Shadow: video dari jadwal ini hanya untuk perbandingan, berhenti di persetujuan naskah, dan tidak pernah dikirim.");
  }
  return translate("Sungguhan, mode {mode}: video berikutnya berjalan sampai siap terbit dan menunggu persetujuan Anda.", {
    mode: modeLabel(item.mode),
  });
}

/** The activation question names exactly what changes for the next Video. */
function activateQuestion(item: Schedule): string {
  return translate(
    "Nyalakan jadwal sungguhan: video berikutnya dari jadwal ini dibuat dalam mode {mode}, berjalan sampai siap terbit, dan menunggu persetujuan Anda. Lanjutkan?",
    { mode: modeLabel(item.mode) },
  );
}

function Row({
  item,
  skills,
  reload,
}: {
  item: Schedule;
  skills: ProductionSkill[];
  reload: () => void;
}) {
  const { busy, error, run } = useAct(reload);
  const key = { params: { path: { key: item.schedule_key } } };
  const skillId = useId();
  const chosen = item.production_skill ?? "auto";
  const selectedSkill = skills.find((skill) => skill.name === chosen);
  const setSkill = (value: string) =>
    void run(() =>
      unwrap(
        api.POST("/v1/owner/studio/schedules/{key}/production-skill", {
          ...key,
          body: { production_skill: value === "auto" ? null : value },
        }),
      ),
    );
  return (
    <li className="grid gap-1 border-b py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong>{item.schedule_key}</strong>
        <code>{item.cron}</code>
        <span className="muted">
          {item.preset_key}, {translate("mode")} {modeLabel(item.mode)}
          {item.active ? "" : translate(", tidak aktif")}
        </span>
      </div>
      <p className="m-0">{scheduleEffect(item)}</p>
      <div className="field">
        <label htmlFor={skillId}>{translate("Skill produksi")}</label>
        <NativeSelect id={skillId} value={chosen} onChange={(e) => setSkill(e.target.value)}>
          <option value="auto">{translate("Otomatis")}</option>
          {skills.map((skill) => (
            <option key={skill.name} value={skill.name} disabled={!skill.available}>
              {skill.name}
              {skill.available ? "" : translate(" (tidak tersedia)")}
            </option>
          ))}
        </NativeSelect>
        <span className="muted">
          {selectedSkill
            ? `${selectedSkill.description} ${translate("Gaya yang cocok:")} ${selectedSkill.compatible_styles.join(", ")}`
            : translate("Ikuti alur bawaan Studio (video-write).")}
        </span>
      </div>
      <p className="muted m-0 text-sm">
        {translate("Berikutnya:")} {item.next_fire_at ? when(item.next_fire_at) : translate("belum dihitung")}
      </p>
      <div className="actions">
        {item.shadow ? (
          <Confirm
            label={translate("Nyalakan jadwal sungguhan")}
            question={activateQuestion(item)}
            confirmLabel={translate("Nyalakan")}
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
            {translate("Kembalikan ke shadow")}
          </Button>
        )}
        {!item.shadow && (
          <span className="muted">
            {translate(
              "Membatalkan pencarian topik yang belum berjalan. Video yang sudah dibuat jadwal ini tetap berjalan sampai siap terbit; satu-satunya unggahan menunggu persetujuan Anda. Hentikan sendiri dari halaman Video bila perlu.",
            )}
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
  const skills = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/production-skills")), []),
    false,
  );
  const skillItems: ProductionSkill[] = skills.data ?? [];
  return (
    <SectionCard
      icon="clock"
      title={translate("Jadwal Studio")}
      note={translate(
        "Jadwal shadow tidak pernah mengirim video. Jadwal sungguhan berjalan sampai video siap terbit; tidak ada unggahan, publik atau privat, tanpa persetujuan Anda.",
      )}
    >
      <Loaded resource={schedules} what={translate("jadwal")}>
        {(items) =>
          items.length === 0 ? (
            <p className="empty">{translate("Belum ada jadwal. Jadwal dibuat dengan perintah schedule set.")}</p>
          ) : (
            <ul className="m-0 list-none p-0">
              {items.map((item) => (
                <Row
                  key={item.schedule_key}
                  item={item}
                  skills={skillItems}
                  reload={schedules.reload}
                />
              ))}
            </ul>
          )
        }
      </Loaded>
    </SectionCard>
  );
}
