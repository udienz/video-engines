import { useCallback, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
import { elapsed, millionTokens, rupiah } from "../format";
import { useResource } from "../hooks";
import { SetupNotice } from "../panels/SetupNotice";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { INPUT_TYPES, languageLabel, MODES, MODE_KEYS, startingPreset, styleAllowedFor, styleLabel, skillLabel } from "../studioLabels";
import { VisualStyles } from "./VisualStyles";

type Preset = Schemas["PresetView"];
type ProductionSkill = Schemas["ProductionSkillView"];
type Profile = Schemas["StudioProfileView"];

/** One key per form until the request is accepted, so a double click never makes two Videos. */
const newKey = () => `ui-${crypto.randomUUID()}`;

function Form({ presets }: { presets: Preset[] }) {
  const ids = [useId(), useId(), useId(), useId(), useId(), useId()];
  const [inputType, setInputType] = useState<"brief" | "raw_script">("brief");
  const [inputText, setInputText] = useState("");
  const [presetKey, setPresetKey] = useState(startingPreset(presets));
  const [profileKey, setProfileKey] = useState("");
  const [mode, setMode] = useState<string | null>(null);
  const [category, setCategory] = useState("");
  const [language, setLanguage] = useState("");
  const [style, setStyle] = useState("auto");
  const [duration, setDuration] = useState("");
  const [editorial, setEditorial] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<Error>();
  const [accepted, setAccepted] = useState<Schemas["RequestView"]>();
  const [plan, setPlan] = useState<Schemas["VisualPlan"]>();
  const [skill, setSkill] = useState("auto");
  const preset = presets.find((item) => item.preset_key === presetKey);
  const styles = preset?.visual_styles ?? {};
  const key = useRef(newKey());
  const [label, help, placeholder] = INPUT_TYPES[inputType];
  const skills = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/production-skills")), []),
    false,
  );
  const profiles = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/profiles")), []),
    false,
  );
  const options = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []),
    false,
  );
  // A failed answer never blocks: only a part the server knows was never installed does.
  const setup = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/setup")), []));
  // Only a hint: when it cannot be read the form works without it.
  const costs = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/costs")), []), false);
  const usual = costs.data?.usual.find((item) => item.kind === "develop" && item.format === preset?.format);
  const impossible = setup.data?.can_create === false;
  const languages = options.data?.languages ?? [];
  const skillItems: ProductionSkill[] = skills.data ?? [];
  const selectedSkill = skillItems.find((item) => item.name === skill);
  const profileItems: Profile[] = (profiles.data ?? []).filter((item) => !item.archived_at);
  const selectedProfile = profileItems.find((item) => item.profile_key === profileKey);

  const conflict = !styleAllowedFor(selectedSkill, style);

  const chosenMode = mode ?? "automatic";

  /** A profile fills the form; every filled field stays editable and is still sent explicitly. */
  const applyProfile = (key: string) => {
    setProfileKey(key);
    setPlan(undefined);
    const profile = profileItems.find((item) => item.profile_key === key);
    if (!profile) return;
    setPresetKey(profile.preset_key);
    setSkill(profile.production_skill ?? "auto");
    setMode(profile.mode);
    setStyle(profile.visual_style);
    setCategory(profile.category ?? "");
    setLanguage(profile.language);
    setDuration(String(profile.target_duration_seconds));
    setEditorial(profile.editorial_instructions ?? "");
  };

  /** The profile names one preset; another preset means the profile no longer applies. */
  const choosePreset = (key: string) => {
    setPresetKey(key);
    if (selectedProfile && selectedProfile.preset_key !== key) setProfileKey("");
  };

  /** The request the form describes, so creating and checking send the same thing. */
  const bodyOf = (): Schemas["StudioRequestV1"] => {
    const overrides: Record<string, unknown> = {};
    if (duration.trim()) overrides.target_duration_seconds = Number(duration);
    if (editorial.trim()) overrides.editorial_direction = editorial.trim();
    if (category.trim()) overrides.content_category = category.trim();
    if (style !== "auto" || selectedProfile?.visual_style) overrides.visual_style = style;
    if (skill !== "auto" || selectedProfile?.production_skill) overrides.production_skill = skill;
    return {
      input_type: inputType,
      input_text: inputText.trim(),
      preset_key: presetKey,
      // Optional fields are omitted, never null: the contract rejects an explicit null.
      ...(language ? { language } : {}),
      mode: chosenMode as "automatic" | "assisted" | "manual",
      ...(Object.keys(overrides).length ? { overrides } : {}),
    };
  };

  const send = async (work: () => Promise<void>) => {
    setSending(true);
    setError(undefined);
    try {
      await work();
    } catch (failure) {
      setPlan(undefined);
      setError(failure as Error);
    } finally {
      setSending(false);
    }
  };

  // One click makes the Video; the server checks the plan in the same call and says why not.
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (sending || conflict || impossible) return;
    const body = bodyOf();
    void send(async () => {
      const reply = await unwrap(
        api.POST("/v1/owner/studio/requests", {
          params: {
            header: { "idempotency-key": key.current },
            ...(profileKey ? { query: { profile_key: profileKey } } : {}),
          },
          body,
        }),
      );
      setPlan(undefined);
      setAccepted(reply);
      key.current = newKey();
    });
  };

  const check = () => {
    if (sending || conflict) return;
    const body = bodyOf();
    void send(async () => {
      setPlan(
        await unwrap(
          api.POST("/v1/owner/studio/preflight", {
            params: profileKey ? { query: { profile_key: profileKey } } : {},
            body,
          }),
        ),
      );
    });
  };

  if (accepted) {
    return (
      <div className="panel" role="status">
        <h2>{translate("Permintaan diterima")}</h2>
        <p>
          {translate("Studio menulis naskah pertama. Progresnya terlihat di halaman Studio; Video bisa dibuka setelah naskahnya selesai")}
          {accepted.video_id ? translate(", dan sudah bisa dibuka.") : "."}
        </p>
        {accepted.notes?.map((message, i) => <p key={i}>{message}</p>)}
        <div className="actions">
          <Button asChild>
            <a href={accepted.video_id ? `#/studio/${encodeURIComponent(accepted.video_id)}` : "#/studio"}>
              {accepted.video_id ? translate("Buka Video") : translate("Ke daftar Video")}
            </a>
          </Button>
          <Button variant="outline" type="button" onClick={() => setAccepted(undefined)}>
            {translate("Buat Video lain")}
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form className="panel" onSubmit={submit} onChange={() => setPlan(undefined)} aria-busy={sending}>
      <fieldset disabled={sending} className="studio-inputs">
        <div className="fields">
          <div className="field">
            <label htmlFor={ids[0]}>{translate("Jenis masukan")}</label>
            <NativeSelect
              id={ids[0]}
              value={inputType}
              onChange={(e) => setInputType(e.target.value as "brief" | "raw_script")}
            >
              {Object.entries(INPUT_TYPES).map(([value, [text]]) => (
                <option key={value} value={value}>
                  {translate(text)}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="field wide">
            <label htmlFor={ids[1]}>{translate(label)}</label>
            <span className="muted" id={`${ids[1]}-help`}>
              {translate(help)}
            </span>
            <Textarea
              id={ids[1]}
              name="input_text"
              required
              minLength={3}
              rows={8}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              placeholder={translate(placeholder)}
              aria-describedby={`${ids[1]}-help`}
            />
          </div>
          <div className="field">
            <label htmlFor={ids[2]}>{translate("Format")}</label>
            <NativeSelect id={ids[2]} value={presetKey} onChange={(e) => choosePreset(e.target.value)}>
              {presets.map((item) => (
                <option key={item.preset_key} value={item.preset_key}>
                  {item.title}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">{translate("Menentukan merek, ukuran layar, dan panjang video.")}</span>
          </div>
          <div className="field">
            <label htmlFor={ids[3]}>{translate("Bahasa")}</label>
            <NativeSelect
              id={ids[3]}
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              <option value="">{translate("Ikuti format")}</option>
              {languages.map((code) => (
                <option key={code} value={code}>
                  {languageLabel(code)}
                </option>
              ))}
            </NativeSelect>
            {options.error && <Failure error={options.error} />}
          </div>
        </div>
        {conflict && <p role="alert">{translate("Gaya dan skill tidak cocok. Pilih gaya yang cocok atau ubah skill ke Otomatis.")}</p>}
        <VisualStyles
          styles={Object.fromEntries(
            Object.entries(styles).filter(([key]) => key === style || styleAllowedFor(selectedSkill, key)),
          )}
          selected={style}
          onChange={setStyle}
        />
        <details className="advanced rounded-lg border border-input px-4">
          <summary>{translate("Pengaturan lanjutan")}</summary>
          <p className="muted">{translate("Semua sudah punya nilai bawaan. Ubah hanya bila perlu.")}</p>
          <div className="fields">
            <div className="field">
              <label htmlFor={ids[5]}>{translate("Profil editorial (opsional)")}</label>
              <NativeSelect id={ids[5]} value={profileKey} onChange={(e) => applyProfile(e.target.value)}>
                <option value="">{translate("Tanpa profil")}</option>
                {profileItems.map((item) => (
                  <option key={item.profile_key} value={item.profile_key} disabled={!item.preset_active}>
                    {item.title}
                    {item.preset_active ? "" : translate(" (format tidak aktif)")}
                  </option>
                ))}
              </NativeSelect>
              <span className="muted">
                {selectedProfile
                  ? translate("{title} mengisi kolom di bawah; semuanya masih bisa Anda ubah.", {
                      title: selectedProfile.title,
                    })
                  : translate("Mengisi kategori, gaya, durasi, bahasa, dan skill sekaligus.")}
              </span>
              {profiles.error && <Failure error={profiles.error} />}
            </div>
            <div className="field">
              <label htmlFor={ids[4]}>{translate("Mode")}</label>
              <NativeSelect id={ids[4]} value={chosenMode} onChange={(e) => setMode(e.target.value)}>
                {MODE_KEYS.map((value) => (
                  <option key={value} value={value}>
                    {translate(MODES[value][0])}
                  </option>
                ))}
              </NativeSelect>
              <span className="muted">{translate(MODES[chosenMode]?.[1] ?? "")}</span>
            </div>
            <div className="field">
              <label htmlFor={ids[0] + "-category"}>{translate("Kategori konten (opsional)")}</label>
              <Input
                id={ids[0] + "-category"}
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                placeholder={translate("Misalnya legenda Indonesia atau sains")}
              />
            </div>
            <div className="field wide">
              <label htmlFor={ids[0] + "-skill"}>{translate("Skill produksi")}</label>
              <NativeSelect
                id={ids[0] + "-skill"}
                value={skill}
                onChange={(e) => setSkill(e.target.value)}
              >
                <option value="auto">{translate("Otomatis")}</option>
                {skillItems.map((item) => (
                  <option
                    key={item.name}
                    value={item.name}
                    disabled={!item.available || !styleAllowedFor(item, style)}
                  >
                    {skillLabel(item.name)}
                    {item.available ? "" : translate(" (tidak tersedia)")}
                  </option>
                ))}
              </NativeSelect>
              <span className="muted">
                {selectedSkill
                  ? `${selectedSkill.description} ${translate("Gaya yang cocok:")} ${selectedSkill.compatible_styles.join(", ")}`
                  : translate("Otomatis: cerita dan naskah jadi memakai skill cerita, selain itu skill penjelasan sains.")}
              </span>
              {skills.error && <Failure error={skills.error} />}
            </div>
            <div className="field">
              <label htmlFor={`${ids[0]}-duration`}>{translate("Durasi target (detik)")}</label>
              <Input
                id={`${ids[0]}-duration`}
                type="number"
                min={preset?.min_seconds}
                max={preset?.max_seconds}
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
              />
            </div>
            <div className="field wide">
              <label htmlFor={`${ids[0]}-editorial`}>{translate("Arahan editorial")}</label>
              <Textarea
                id={`${ids[0]}-editorial`}
                rows={3}
                value={editorial}
                onChange={(e) => setEditorial(e.target.value)}
              />
            </div>
          </div>
        </details>
      </fieldset>
      <SetupNotice setup={setup.data} />
      {plan && (
        <section role="status">
          <h2>{translate("Rencana produksi")}</h2>
          <p>{styleLabel(styles[plan.style] ?? plan.style)} · {plan.width}×{plan.height} · {translate("{seconds} detik", { seconds: plan.seconds })} · {plan.language}</p>
          {plan.skill && <p>{translate("Skill yang dikenali:")} <code>{plan.skill}</code></p>}
          {plan.blockers.length > 0 && (
            <div className="failure" role="alert">
              <h3>{translate("Produksi terhalang")}</h3>
              {plan.blockers.map((message, i) => <p key={i}>{message}</p>)}
            </div>
          )}
          {plan.notes?.map((message, i) => <p key={i}>{message}</p>)}
        </section>
      )}
      {error && <Failure error={error} />}
      {usual && (
        <p className="muted">
          {translate("Menulis naskah biasanya memakai {use}.", {
            use: [
              millionTokens(usual.tokens),
              usual.estimated_idr !== null && translate("sekitar {amount}", { amount: rupiah(usual.estimated_idr) }),
              usual.seconds !== null && elapsed(usual.seconds),
            ].filter(Boolean).join(", "),
          })}{" "}
          {translate("Dihitung dari {n} naskah berformat sama dalam 30 hari terakhir. Gambar, suara, dan render belum termasuk.", { n: usual.samples })}
        </p>
      )}
      <div className="actions">
        <Button type="submit" disabled={sending || !presetKey || conflict || impossible}>
          {sending ? translate("Memproses…") : translate("Buat Video")}
        </Button>
        <Button type="button" variant="outline" disabled={sending || !presetKey || conflict} onClick={check}>
          {translate("Periksa rencana")}
        </Button>
      </div>
    </form>
  );
}

export function StudioCreate() {
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
    false,
  );
  return (
    <>
      <Loaded resource={presets} what={translate("preset")}>
        {(items) =>
          items.length === 0 ? (
            <p className="empty">{translate("Belum ada format aktif. Jalankan sinkronisasi preset di server.")}</p>
          ) : (
            <Form presets={items} />
          )
        }
      </Loaded>
    </>
  );
}
