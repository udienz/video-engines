import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { languageLabel, MODES, MODE_KEYS, modeLabel, styleAllowedFor } from "../studioLabels";
import { useAct } from "../useAct";
import { UnsavedNote, useUnsaved } from "../unsaved";
import { SectionCard } from "./SectionCard";

type Profile = Schemas["StudioProfileView"];
type Preset = Schemas["PresetView"];
type ProductionSkill = Schemas["ProductionSkillView"];

const STYLE_LABEL: Record<string, string> = {
  auto: "Otomatis",
  "cartoon-2d": "Kartun 2D",
  "cartoon-2.5d": "Kartun 2.5D",
  "full-3d": "Full 3D",
};

/** One compact row: what the profile would run, and whether it may be chosen now. */
function Row({
  item,
  edit,
  copy,
  reload,
}: {
  item: Profile;
  edit: () => void;
  copy: () => void;
  reload: () => void;
}) {
  const { busy, error, run } = useAct(reload);
  const key = { params: { path: { profile_key: item.profile_key } } };
  return (
    <li className="grid gap-1 border-b py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong>{item.title}</strong>
        {item.category && <span>{item.category}</span>}
        <span>
          {item.format} · {item.width} × {item.height}
        </span>
        <span>{translate("{seconds} detik", { seconds: item.target_duration_seconds })}</span>
        <span>{translate(STYLE_LABEL[item.visual_style] ?? item.visual_style)}</span>
        <span>{languageLabel(item.language)}</span>
        <span className="muted">
          {item.production_skill ?? translate("Skill otomatis")} · {modeLabel(item.mode)}
        </span>
      </div>
      <p className="muted m-0 text-sm">
        {item.preset_title} · {item.profile_key}
        {item.archived_at ? translate(" · diarsipkan") : ""}
      </p>
      <div className="actions">
        {!item.archived_at && (
          <Button variant="outline" onClick={edit}>
            {translate("Edit profil")}
          </Button>
        )}
        <Button variant="outline" onClick={copy}>
          {translate("Duplikat")}
        </Button>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void run(() =>
              unwrap(
                api.POST(
                  item.archived_at
                    ? "/v1/owner/studio/profiles/{profile_key}/restore"
                    : "/v1/owner/studio/profiles/{profile_key}/archive",
                  key,
                ),
              ),
            )
          }
        >
          {item.archived_at ? translate("Pulihkan") : translate("Arsipkan")}
        </Button>
      </div>
      {error && <Failure error={error} />}
    </li>
  );
}

function ProfileForm({
  presets,
  skills,
  languages,
  platforms,
  item,
  done,
}: {
  presets: Preset[];
  skills: ProductionSkill[];
  languages: string[];
  platforms: string[];
  item?: Profile;
  done: () => void;
}) {
  const ids = [useId(), useId(), useId(), useId(), useId()];
  const destinations = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []),
    false,
  );
  const { busy, error, run } = useAct(done);
  const [touched, setTouched] = useState(false);
  useUnsaved(touched);
  const [presetKey, setPresetKey] = useState(item?.preset_key ?? presets[0]?.preset_key ?? "");
  const [style, setStyle] = useState(item?.visual_style ?? "");
  const [skill, setSkill] = useState(item?.production_skill ?? "");
  const chosenSkill = skills.find((entry) => entry.name === skill);
  const preset = presets.find((entry) => entry.preset_key === presetKey);
  const channels = (destinations.data ?? []).filter(
    (destination) =>
      destination.brand_id === preset?.brand_id &&
      destination.readiness === "ready" &&
      platforms.includes(destination.platform),
  );
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy || !styleAllowedFor(chosenSkill, style)) return;
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim() || null;
    const seconds = text("target_duration_seconds");
    const body: Schemas["StudioProfileIn"] = {
      title: String(form.get("title") ?? "").trim(),
      preset_key: presetKey,
      configuration: {
        category: text("category"),
        editorial_instructions: text("editorial_instructions"),
        target_duration_seconds: seconds ? Number(seconds) : null,
        visual_style: (style || null) as Schemas["StudioProfileConfig"]["visual_style"],
        production_skill: skill || null,
        destination_id: text("destination_id"),
        language: text("language"),
        mode: text("mode") as Schemas["StudioProfileConfig"]["mode"],
      },
    };
    void run(async () => {
      if (item) {
        await unwrap(
          api.PUT("/v1/owner/studio/profiles/{profile_key}", {
            params: { path: { profile_key: item.profile_key } },
            body,
          }),
        );
      } else {
        await unwrap(api.POST("/v1/owner/studio/profiles", { body }));
      }
    });
  };
  return (
    <form className="mt-4 grid gap-2 border-t pt-4" onSubmit={submit} onChange={() => setTouched(true)} aria-busy={busy}>
      <h3>{item ? translate("Edit profil") : translate("Profil baru")}</h3>
      <div className="fields">
        <label>
          {translate("Nama profil")}
          <Input name="title" defaultValue={item?.title ?? ""} required maxLength={200} />
        </label>
        <div className="field">
          <label htmlFor={ids[0]}>{translate("Preset")}</label>
          <NativeSelect
            id={ids[0]}
            value={presetKey}
            onChange={(event) => setPresetKey(event.target.value)}
          >
            {presets.map((entry) => (
              <option key={entry.preset_key} value={entry.preset_key}>
                {entry.title}
              </option>
            ))}
            {item && !presets.some((entry) => entry.preset_key === item.preset_key) && (
              <option value={item.preset_key}>{item.preset_title}</option>
            )}
          </NativeSelect>
          <span className="muted">
            {preset
              ? `${preset.format} · ${String(preset.defaults.width)} × ${String(preset.defaults.height)}`
              : translate("Menentukan brand, format, dan durasi bawaan.")}
          </span>
        </div>
        <label>
          {translate("Kategori")}
          <Input name="category" defaultValue={item?.category ?? ""} maxLength={150} />
        </label>
        <div className="field wide">
          <label htmlFor={ids[1]}>{translate("Instruksi editorial")}</label>
          <Textarea
            id={ids[1]}
            name="editorial_instructions"
            rows={3}
            defaultValue={item?.editorial_instructions ?? ""}
            maxLength={5000}
          />
        </div>
        <div className="field">
          <label htmlFor={ids[2]}>{translate("Gaya visual")}</label>
          <NativeSelect
            id={ids[2]}
            name="visual_style"
            value={style}
            onChange={(event) => setStyle(event.target.value)}
          >
            {(preset?.visual_styles
              ? Object.entries(preset.visual_styles).filter(([value]) => value !== "auto")
              : []
            ).map(([value, label]) => (
              <option
                key={value}
                value={value}
                disabled={
                  /belum tersedia/i.test(label) || !styleAllowedFor(chosenSkill, value)
                }
              >
                {translate(STYLE_LABEL[value] ?? label)}
              </option>
            ))}
            <option value="">{translate("Otomatis")}</option>
          </NativeSelect>
        </div>
        <label>
          {translate("Durasi target (detik)")}
          <Input
            type="number"
            name="target_duration_seconds"
            defaultValue={item?.target_duration_seconds ?? ""}
            min={preset?.format === "long" ? 60 : 15}
            max={preset?.format === "long" ? 3600 : 180}
          />
        </label>
        <label>
          {translate("Bahasa")}
          <NativeSelect name="language" defaultValue={item?.language ?? ""}>
            <option value="">{translate("Ikuti preset")}</option>
            {languages.map((code) => (
              <option key={code} value={code}>
                {languageLabel(code)}
              </option>
            ))}
            {item && !languages.includes(item.language) && (
              <option value={item.language}>{languageLabel(item.language)}</option>
            )}
          </NativeSelect>
        </label>
        <div className="field">
          <label htmlFor={ids[3]}>{translate("Skill produksi")}</label>
          <NativeSelect
            id={ids[3]}
            name="production_skill"
            value={skill}
            onChange={(event) => setSkill(event.target.value)}
          >
            <option value="">{translate("Otomatis")}</option>
            {skills.map((entry) => (
              <option
                key={entry.name}
                value={entry.name}
                disabled={!entry.available || !styleAllowedFor(entry, style)}
              >
                {entry.name}
              </option>
            ))}
            {item?.production_skill &&
              !skills.some((entry) => entry.name === item.production_skill) && (
                <option value={item.production_skill}>{item.production_skill}</option>
              )}
          </NativeSelect>
          {!styleAllowedFor(chosenSkill, style) && <p role="alert">{translate("Gaya dan skill tidak cocok. Pilih gaya yang cocok atau ubah skill ke Otomatis.")}</p>}
          {chosenSkill && (
            <span className="muted">
              {translate("Gaya yang cocok:")} {chosenSkill.compatible_styles.join(", ")}
            </span>
          )}
        </div>
        {(channels.length > 0 || item?.destination_id) && (
          <label>
            {translate("Tujuan")}
            <NativeSelect name="destination_id" defaultValue={item?.destination_id ?? ""}>
              <option value="">{translate("Ikuti preset")}</option>
              {item?.destination_id &&
                !channels.some((channel) => channel.id === item.destination_id) && (
                  <option value={item.destination_id}>{item.destination_id}</option>
                )}
              {channels.map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.label}
                </option>
              ))}
            </NativeSelect>
          </label>
        )}
        <div className="field">
          <label htmlFor={ids[4]}>{translate("Mode")}</label>
          <NativeSelect id={ids[4]} name="mode" defaultValue={item?.mode ?? ""}>
            <option value="">{translate("Ikuti preset")}</option>
            {MODE_KEYS.map((value) => (
              <option key={value} value={value}>
                {translate(MODES[value][0])}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {destinations.error && <Failure error={destinations.error} />}
      {error && <Failure error={error} />}
      <UnsavedNote show={touched} />
      <div className="actions">
        <Button
          type="submit"
          disabled={busy || !presetKey || !styleAllowedFor(chosenSkill, style)}
        >
          {translate("Simpan profil")}
        </Button>
        <Button type="button" variant="outline" onClick={done}>
          {translate("Batal")}
        </Button>
      </div>
    </form>
  );
}

/** Editorial profiles: reusable settings both Create Video and a schedule can follow. */
export function StudioProfiles() {
  const [editor, setEditor] = useState<{ item?: Profile }>();
  const [copy, setCopy] = useState<Profile>();
  const profiles = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/profiles")), []),
    false,
  );
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
    false,
  );
  const skills = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/production-skills")), []),
    false,
  );
  const options = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []),
    false,
  );
  const { busy, error, run } = useAct(() => profiles.reload());
  const key = { params: { path: { profile_key: copy?.profile_key ?? "" } } };
  return (
    <SectionCard
      icon="layers"
      title={translate("Profil editorial")}
      note={translate(
        "Sekumpulan pilihan editorial dan produksi yang bisa dipakai ulang di Create Video dan jadwal. Mengubah profil tidak mengubah Video atau jadwal yang sudah dibuat darinya.",
      )}
    >
      <Loaded resource={profiles} what={translate("profil")}>
        {(items) =>
          items.length === 0 ? (
            <p className="empty">{translate("Belum ada profil. Buat yang pertama di bawah.")}</p>
          ) : (
            <ul className="m-0 list-none p-0">
              {items.map((item) => (
                <Row
                  key={item.profile_key}
                  item={item}
                  edit={() => setEditor({ item })}
                  copy={() => setCopy(item)}
                  reload={profiles.reload}
                />
              ))}
            </ul>
          )
        }
      </Loaded>
      <div className="actions">
        <Button variant="outline" onClick={() => setEditor({})}>
          {translate("Profil baru")}
        </Button>
        {editor && (
          <Button variant="outline" onClick={() => setEditor(undefined)}>
            {translate("Batal")}
          </Button>
        )}
      </div>
      {copy && (
        <div className="actions">
          <p>{translate("Duplikat {title}?", { title: copy.title })}</p>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await unwrap(
                  api.POST("/v1/owner/studio/profiles/{profile_key}/duplicate", {
                    ...key,
                    body: {},
                  }),
                );
                setCopy(undefined);
              })
            }
          >
            {translate("Buat duplikat")}
          </Button>
          <Button variant="outline" onClick={() => setCopy(undefined)}>
            {translate("Batal")}
          </Button>
        </div>
      )}
      {error && <Failure error={error} />}
      {editor && (
        <ProfileForm
          key={editor.item?.profile_key ?? "new"}
          item={editor.item}
          presets={presets.data ?? []}
          skills={skills.data ?? []}
          languages={options.data?.languages ?? []}
          platforms={options.data?.publishing_platforms ?? []}
          done={() => {
            profiles.reload();
            setEditor(undefined);
          }}
        />
      )}
    </SectionCard>
  );
}
