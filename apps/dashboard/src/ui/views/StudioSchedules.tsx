import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { MODES, MODE_KEYS, modeLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { SectionCard } from "./SectionCard";

type Schedule = Schemas["StudioScheduleView"];
type ProductionSkill = Schemas["ProductionSkillView"];
type Preset = Schemas["PresetView"];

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

/** Make or replace a schedule: the same save calls the schedule endpoint the CLI used. */
function ScheduleForm({
  presets,
  skills,
  reload,
}: {
  presets: Preset[];
  skills: ProductionSkill[];
  reload: () => void;
}) {
  const ids = [useId(), useId(), useId(), useId(), useId()];
  const { busy, error, run } = useAct(reload);
  const [key, setKey] = useState("");
  const [cron, setCron] = useState("");
  const [presetKey, setPresetKey] = useState(presets[0]?.preset_key ?? "");
  const [mode, setMode] = useState("automatic");
  const [shadow, setShadow] = useState(true);
  const [active, setActive] = useState(true);
  const [skill, setSkill] = useState("auto");
  const chosenPreset = presetKey || presets[0]?.preset_key || "";
  const valid = /^[a-z][a-z0-9_-]{0,62}$/.test(key) && cron.trim() !== "" && chosenPreset !== "";
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!valid || busy) return;
    void run(async () => {
      await unwrap(
        api.PUT("/v1/owner/studio/schedules/{key}", {
          params: { path: { key } },
          body: {
            cron: cron.trim(),
            preset_key: chosenPreset,
            mode: mode as "automatic" | "assisted" | "manual",
            shadow,
            active,
            production_skill: skill === "auto" ? null : skill,
          },
        }),
      );
      setKey("");
    });
  };
  return (
    <form className="mt-4 grid gap-2 border-t pt-4" onSubmit={submit} aria-busy={busy}>
      <h3>{translate("Jadwal baru")}</h3>
      <p className="muted m-0">
        {translate("Simpan dengan kunci yang sudah ada untuk mengubah jadwal itu.")}
      </p>
      <div className="fields">
        <div className="field">
          <label htmlFor={ids[0]}>{translate("Kunci jadwal")}</label>
          <Input
            id={ids[0]}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="daily"
            required
          />
        </div>
        <div className="field">
          <label htmlFor={ids[1]}>{translate("Jadwal (cron, Asia/Jakarta)")}</label>
          <Input
            id={ids[1]}
            value={cron}
            onChange={(e) => setCron(e.target.value)}
            placeholder="0 3 * * *"
            required
          />
        </div>
        <div className="field">
          <label htmlFor={ids[2]}>{translate("Preset")}</label>
          <NativeSelect
            id={ids[2]}
            value={chosenPreset}
            onChange={(e) => setPresetKey(e.target.value)}
          >
            {presets.map((item) => (
              <option key={item.preset_key} value={item.preset_key}>
                {item.title}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="field">
          <label htmlFor={ids[3]}>{translate("Mode")}</label>
          <NativeSelect id={ids[3]} value={mode} onChange={(e) => setMode(e.target.value)}>
            {MODE_KEYS.map((value) => (
              <option key={value} value={value}>
                {translate(MODES[value][0])}
              </option>
            ))}
          </NativeSelect>
          <span className="muted">{translate(MODES[mode]?.[1] ?? "")}</span>
        </div>
        <div className="field">
          <label htmlFor={ids[4]}>{translate("Skill produksi")}</label>
          <NativeSelect id={ids[4]} value={skill} onChange={(e) => setSkill(e.target.value)}>
            <option value="auto">{translate("Otomatis")}</option>
            {skills.map((item) => (
              <option key={item.name} value={item.name} disabled={!item.available}>
                {item.name}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={shadow} onChange={(e) => setShadow(e.target.checked)} />
          {translate("Shadow (berhenti di persetujuan naskah)")}
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          {translate("Aktif")}
        </label>
      </div>
      {error && <Failure error={error} />}
      <div className="actions">
        <Button type="submit" disabled={busy || !valid}>
          {translate("Simpan jadwal")}
        </Button>
      </div>
    </form>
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
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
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
            <p className="empty">{translate("Belum ada jadwal. Buat yang pertama di bawah.")}</p>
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
      <ScheduleForm
        presets={presets.data ?? []}
        skills={skillItems}
        reload={schedules.reload}
      />
    </SectionCard>
  );
}
