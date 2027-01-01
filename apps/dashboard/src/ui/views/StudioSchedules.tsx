import { TargetChecks } from "./PublicationTargets";
import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
import { intlLocale } from "../preferences";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { SetupNotice } from "../panels/SetupNotice";
import { Failure, Loaded } from "../parts";
import { Confirm } from "../studioActions";
import { MODES, MODE_KEYS, destinationsOf, modeLabel, startingPreset, styleAllowedFor, taskStatusLabel, styleLabel, skillLabel } from "../studioLabels";
import { useAct } from "../useAct";
import { UnsavedNote, useUnsaved } from "../unsaved";
import { SectionCard } from "./SectionCard";

type Schedule = Schemas["StudioScheduleView"];
type ProductionSkill = Schemas["ProductionSkillView"];
type Preset = Schemas["PresetView"];
type Profile = Schemas["StudioProfileView"];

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
  reload, edit, defaultLanguage, impossible,
}: {
  impossible: boolean;
  defaultLanguage: string;
  edit: (duplicate: boolean) => void;
  item: Schedule;
  reload: () => void;
}) {
  const { busy, error, run } = useAct(reload);
  const key = { params: { path: { key: item.schedule_key } } };
  const [history, setHistory] = useState<Schemas["ScheduleOccurrence"][]>();
  const [runKey, setRunKey] = useState(() => crypto.randomUUID());
  const showHistory = () => void run(async () => {
    setHistory(await unwrap(api.GET("/v1/owner/studio/schedules/{key}/history", key)));
  });
  const date = (value: string) => new Date(value).toLocaleString(intlLocale(), {
    timeZone: item.configuration?.timezone ?? "Asia/Jakarta", timeZoneName: "short",
  });
  return (
    <li className="grid gap-1 border-b py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong>{item.configuration?.display_name ?? item.schedule_key}</strong>
        <span>{item.configuration?.category} {item.configuration?.language ?? defaultLanguage}</span>
        <code>{item.cron}</code>
        <span className="muted">
          {item.preset_key}, {translate("mode")} {modeLabel(item.mode)}
          {item.active ? "" : translate(", tidak aktif")}
        </span>
        {item.profile_key && (
          <span className="muted">
            {translate("profil")} <code>{item.profile_key}</code>
          </span>
        )}
      </div>
      <p className="m-0">{item.archived_at ? translate("Diarsipkan") : scheduleEffect(item)}</p>
      <p>{translate("Eksekusi terakhir")} {item.last_fired_at ? date(item.last_fired_at) : "—"} {item.last_result && taskStatusLabel(item.last_result)}</p>
      <div className="actions">
        {!item.archived_at && <>
          <Button variant="outline" onClick={() => edit(false)}>{translate("Edit jadwal")}</Button>
          {item.profile_key && (
            <Button
              variant="outline"
              disabled={busy}
              onClick={() =>
                void run(() =>
                  unwrap(api.POST("/v1/owner/studio/schedules/{key}/profile", key)),
                )
              }
            >
              {translate("Terapkan ulang profil")}
            </Button>
          )}
          <Button variant="outline" disabled={busy || impossible} onClick={() => void run(async () => {
            await unwrap(api.POST("/v1/owner/studio/schedules/{key}/run", {...key, body: {operation_id: runKey}}));
            setRunKey(crypto.randomUUID());
          })}>{translate("Jalankan sekarang")}</Button>
          <Button variant="outline" disabled={busy} onClick={() => void run(() => unwrap(api.POST("/v1/owner/studio/schedules/{key}/state", {...key, body: {active: !item.active}})))}>{item.active ? translate("Jeda") : translate("Lanjutkan")}</Button>
          <Button variant="outline" disabled={busy} onClick={() => void run(() => unwrap(api.POST("/v1/owner/studio/schedules/{key}/archive", key)))}>{translate("Arsipkan")}</Button>
        </>}
        <Button variant="outline" onClick={() => edit(true)}>{translate("Duplikat")}</Button>
        <Button variant="outline" disabled={busy} onClick={showHistory}>{translate("Riwayat")}</Button>
      </div>
      {history && (history.length ? <ul>{history.map(h => <li key={h.task_id}>
        {date(h.created_at)} · {taskStatusLabel(h.status)} {h.request_id} {h.video_id && <a href={`#/studio/${h.video_id}`}>{h.video_id}</a>}
      </li>)}</ul> : <p>{translate("Belum ada eksekusi.")}</p>)}
      {!item.archived_at && <>
      <p className="muted m-0 text-sm">
        {translate("Berikutnya:")} {item.active && item.next_fire_at ? date(item.next_fire_at) : translate("belum dihitung")}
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
      </>}
      {error && <Failure error={error} />}
    </li>
  );
}

/** Make or replace a schedule: the same save calls the schedule endpoint the CLI used. */
function ScheduleForm({ presets, skills, profiles, reload, item, duplicate, languages, platforms }: {
  presets: Preset[]; skills: ProductionSkill[]; profiles: Profile[]; reload: () => void; item?: Schedule; duplicate?: boolean; languages: string[]; platforms: string[];
}) {
  const cfg = item?.configuration;
  const destinations = useResource(useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []), false);
  const ids = [useId(), useId(), useId(), useId(), useId(), useId()];
  const { busy, error, run } = useAct(reload);
  const [touched, setTouched] = useState(false);
  useUnsaved(touched);
  const [key] = useState(() => item && !duplicate ? item.schedule_key : `schedule-${crypto.randomUUID()}`);
  const [expression, setCron] = useState(item?.cron ?? "");
  const simple = item?.cron.match(/^(\d+) (\d+) \* \* (\*|[0-6])$/);
  const [frequency, setFrequency] = useState(!item || simple?.[3] === "*" ? "daily" : simple ? "weekly" : "custom");
  const [time, setTime] = useState(simple ? simple[2].padStart(2, "0") + ":" + simple[1].padStart(2, "0") : "04:00");
  const [weekday, setWeekday] = useState(simple && simple[3] !== "*" ? simple[3] : "6");
  const [hour, minute] = time.split(":").map(Number);
  const cron = frequency === "custom" ? expression : `${minute} ${hour} * * ${frequency === "weekly" ? weekday : "*"}`;
  const [topicMode, setTopicMode] = useState(cfg?.specific_topic ? "specific" : "auto");
  const [presetKey, setPresetKey] = useState(item?.preset_key ?? startingPreset(presets));
  const [mode, setMode] = useState(item?.mode ?? "automatic");
  const [shadow, setShadow] = useState(item?.shadow ?? true);
  const [active, setActive] = useState(duplicate ? false : item?.active ?? true);
  const [skill, setSkill] = useState(item?.production_skill ?? "auto");
  const [style, setStyle] = useState(cfg?.visual_style === "auto" ? "" : cfg?.visual_style ?? "");
  const [profileKey, setProfileKey] = useState(item?.profile_key ?? "");
  const activeProfiles = profiles.filter(p => !p.archived_at);
  const selectedProfile = activeProfiles.find(p => p.profile_key === profileKey);
  /** A profile fills the fields it owns; the schedule keeps its name, cron, topic and switches. */
  const applyProfile = (key: string) => {
    setProfileKey(key);
    const profile = activeProfiles.find(p => p.profile_key === key);
    if (!profile) return;
    setPresetKey(profile.preset_key);
    setSkill(profile.production_skill ?? "auto");
    setStyle(profile.visual_style === "auto" ? "" : profile.visual_style);
    setMode(profile.mode);
  };
  const chosenSkill = skills.find((entry) => entry.name === skill);
  const conflict = !styleAllowedFor(chosenSkill, style);
  const choosePreset = (key: string) => {
    setPresetKey(key);
    if (selectedProfile && selectedProfile.preset_key !== key) setProfileKey("");
  };
  const profileConfig = selectedProfile
    ? {
        category: selectedProfile.category ?? "",
        instructions: selectedProfile.editorial_instructions ?? "",
        style: selectedProfile.visual_style === "auto" ? "" : selectedProfile.visual_style,
        duration: String(selectedProfile.target_duration_seconds),
        language: selectedProfile.language,
        destinations: selectedProfile.destination_ids,
      }
    : {
        category: cfg?.category ?? "",
        instructions: cfg?.editorial_instructions ?? "",
        style: cfg?.visual_style ?? "",
        duration: String(cfg?.target_duration_seconds ?? ""),
        language: cfg?.language ?? "",
        destinations: cfg?.destination_ids ?? [],
      };
  const profileFormKey = `${profileKey}-${selectedProfile?.profile_key ?? ""}`;
  const chosenPreset = presetKey || startingPreset(presets);
  const preset = presets.find(p => p.preset_key === chosenPreset);
  const channels = destinationsOf(destinations.data ?? [], preset?.brand_id).filter(d =>
    platforms.includes(d.platform));
  const valid =
    /^[a-z][a-z0-9_-]{0,62}$/.test(key) &&
    cron.trim() !== "" &&
    chosenPreset !== "" &&
    !conflict;
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!valid || busy) return;
    const form = new FormData(event.currentTarget);
    const value = (name: string) => String(form.get(name) ?? "").trim() || null;
    void run(async () => {
      await unwrap(
        api.PUT("/v1/owner/studio/schedules/{key}", {
          params: { path: { key } },
          body: {
            create_only: !item || Boolean(duplicate),
            configuration: {
              destination_ids: form.getAll("destinations").map(String), visual_style: style || (selectedProfile?.visual_style ? "auto" : null),
              display_name: value("display_name"), category: value("category"),
              editorial_instructions: value("instructions"), specific_topic: value("topic"),
              timezone: value("timezone") ?? "Asia/Jakarta", language: value("language"),
              target_duration_seconds: value("duration") ? Number(value("duration")) : null,
            },
            cron: cron.trim(),
            preset_key: chosenPreset,
            mode: mode as "automatic" | "assisted" | "manual",
            shadow,
            active,
            production_skill: skill === "auto" && !selectedProfile?.production_skill ? null : skill,
            profile_key: profileKey || null,
          },
        }),
      );

    });
  };
  return (
    <form className="mt-4 grid gap-2 border-t pt-4" onSubmit={submit} onChange={() => setTouched(true)} aria-busy={busy}>
      <h3>{item && !duplicate ? translate("Edit jadwal") : translate("Jadwal baru")}</h3>
      <div className="fields">
        <label>{translate("Nama jadwal")}<Input name="display_name" defaultValue={cfg?.display_name ?? item?.schedule_key} required /></label>
        <div className="field">
          <label htmlFor={ids[5]}>{translate("Profil editorial (opsional)")}</label>
          <NativeSelect id={ids[5]} value={profileKey} onChange={e => applyProfile(e.target.value)}>
            <option value="">{translate("Tanpa profil")}</option>
            {activeProfiles.map(p => (
              <option key={p.profile_key} value={p.profile_key} disabled={!p.preset_active}>
                {p.title}{p.preset_active ? "" : translate(" (format tidak aktif)")}
              </option>
            ))}
            {item?.profile_key && !activeProfiles.some(p => p.profile_key === item.profile_key) && (
              <option disabled value={item.profile_key}>{item.profile_key}</option>
            )}
          </NativeSelect>
          <span className="muted">
            {translate("Mengisi kategori, instruksi, gaya, durasi, bahasa, tujuan, mode, dan skill. Mengubah profil tidak mengubah jadwal ini sampai Anda menekan terapkan ulang.")}
          </span>
        </div>
        <label>{translate("Kategori")}<Input key={profileFormKey + "-category"} name="category" defaultValue={profileConfig.category} /></label>
        <label>{translate("Instruksi editorial")}<Textarea key={profileFormKey + "-instructions"} name="instructions" defaultValue={profileConfig.instructions} /></label>
        <label>{translate("Topik")}<NativeSelect value={topicMode} onChange={e => setTopicMode(e.target.value)}>
          <option value="auto">{translate("Otomatis")}</option><option value="specific">{translate("Topik tertentu")}</option>
        </NativeSelect></label>
        {topicMode === "specific" && <label>{translate("Topik tertentu")}<Input required name="topic" defaultValue={cfg?.specific_topic ?? ""}/></label>}
        <label>{translate("Frekuensi")}<NativeSelect value={frequency} onChange={e => setFrequency(e.target.value)}>
          <option value="daily">{translate("Harian")}</option><option value="weekly">{translate("Mingguan")}</option><option value="custom">{translate("Kustom")}</option>
        </NativeSelect></label>
        {frequency === "custom" ? <label>{translate("Ekspresi cron")}<Input required value={expression} onChange={e => setCron(e.target.value)} /></label> :
          <label>{translate("Waktu")}<Input required type="time" value={time} onChange={e => setTime(e.target.value)} /></label>}
        {frequency === "weekly" && <label>{translate("Hari")}<NativeSelect value={weekday} onChange={e => setWeekday(e.target.value)}>{["Minggu","Senin","Selasa","Rabu","Kamis","Jumat","Sabtu"].map((day,index) => <option key={day} value={index}>{translate(day)}</option>)}</NativeSelect></label>}
        <div className="field">
          <label htmlFor={ids[2]}>{translate("Format")}</label>
          <NativeSelect
            id={ids[2]}
            value={chosenPreset}
            onChange={(e) => choosePreset(e.target.value)}
          >
            {presets.map((item) => (
              <option key={item.preset_key} value={item.preset_key}>
                {item.title}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div><details><summary>{translate("Lanjutan")}</summary><div className="fields">
        {preset && <p>{preset.format} · {String(preset.defaults.width)} × {String(preset.defaults.height)}</p>}
        <TargetChecks key={chosenPreset + profileFormKey} name="destinations" destinations={channels} selected={profileConfig.destinations} />
        {preset?.visual_styles && <label>{translate("Gaya visual")}<NativeSelect key={profileFormKey + "-style"} name="style" value={style} onChange={(e) => setStyle(e.target.value)}>
          <option value="">{translate("Otomatis")}</option>{Object.entries(preset.visual_styles).filter(([key]) => key !== "auto").map(([key,label]) => <option key={key} value={key} disabled={label.includes("belum tersedia") || !styleAllowedFor(chosenSkill, key)}>{styleLabel(label)}</option>)}
        </NativeSelect></label>}
        <label>{translate("Zona waktu")}<Input required name="timezone" defaultValue={cfg?.timezone ?? "Asia/Jakarta"}/></label>
        <label>{translate("Bahasa")}<NativeSelect key={profileFormKey + "-language"} name="language" defaultValue={profileConfig.language}><option value="">{translate("Ikuti format")}</option>{languages.map(code => <option key={code}>{code}</option>)}</NativeSelect></label>
        <label>{translate("Durasi target (detik)")}<Input key={profileFormKey + "-duration"} type="number" name="duration" defaultValue={profileConfig.duration}/></label>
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
            {skills.map((entry) => (
              <option
                key={entry.name}
                value={entry.name}
                disabled={!entry.available || !styleAllowedFor(entry, style)}
              >
                {skillLabel(entry.name)}
              </option>
            ))}
          </NativeSelect>
          {chosenSkill && (
            <span className="muted">
              {translate("Gaya yang cocok:")} {chosenSkill.compatible_styles.join(", ")}
            </span>
          )}
        </div>
      </div>
      </details>
      {conflict && <p role="alert">{translate("Gaya dan skill tidak cocok. Pilih gaya yang cocok atau ubah skill ke Otomatis.")}</p>}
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
      <UnsavedNote show={touched} />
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
  const [editor, setEditor] = useState<{item?: Schedule; duplicate?: boolean}>();
  const options = useResource(useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []), false);
  const schedules = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/schedules")).then((r) => r.items), []),
    false,
  );
  // The server skips every occurrence for the same reason; a failed answer never blocks.
  const setup = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/setup")), []));
  const impossible = setup.data?.can_create === false;
  const skills = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/production-skills")), []),
    false,
  );
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
    false,
  );
  const profiles = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/profiles")), []),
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
      {impossible && <SetupNotice setup={setup.data} />}
      <Loaded resource={schedules} what={translate("jadwal")}>
        {(items) =>
          items.length === 0 ? (
            <p className="empty">{translate("Belum ada jadwal. Buat yang pertama di bawah.")}</p>
          ) : (
            <ul className="m-0 list-none p-0">
              {items.map((item) => (
                <Row
                  key={item.schedule_key}
                  defaultLanguage={String(presets.data?.find(p => p.preset_key === item.preset_key)?.defaults.language ?? "")}
                  edit={duplicate => setEditor({item, duplicate})}
                  impossible={impossible}
                  item={item}
                  reload={schedules.reload}
                />
              ))}
            </ul>
          )
        }
      </Loaded>
      <Button variant="outline" onClick={() => setEditor({})}>{translate("Jadwal baru")}</Button>
      {editor && <Button variant="outline" onClick={() => setEditor(undefined)}>{translate("Batal")}</Button>}
      {editor && <ScheduleForm key={`${editor.item?.schedule_key}-${editor.duplicate}`} {...editor}
        platforms={options.data?.publishing_platforms ?? []}
        languages={options.data?.languages ?? []}
        presets={presets.data ?? []}
        profiles={profiles.data ?? []}
        skills={skillItems}
        reload={() => { schedules.reload(); setEditor(undefined); }}
      />}
    </SectionCard>
  );
}
