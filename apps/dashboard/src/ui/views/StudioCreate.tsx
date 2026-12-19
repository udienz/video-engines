import { useCallback, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Failure, Loaded } from "../parts";
import { INPUT_TYPES, MODES, MODE_KEYS } from "../studioLabels";
import { VisualStyles } from "./VisualStyles";

type Preset = Schemas["PresetView"];
type ProductionSkill = Schemas["ProductionSkillView"];

const LANGUAGES: [string, string][] = [
  ["", "Ikuti preset"],
  ["id-ID", "Indonesia"],
  ["en-US", "Inggris"],
];

const ADVANCED = [
  ["target_duration_seconds", "Durasi target (detik)", "number"],
  ["audience", "Target audiens", "text"],
  ["editorial_direction", "Arahan editorial", "textarea"],
  ["references", "Referensi", "textarea"],
  ["voice", "Preferensi suara", "text"],
  ["subtitles", "Subtitle (ya atau tidak)", "text"],
] as const;

/** One key per form until the request is accepted, so a double click never makes two Videos. */
const newKey = () => `ui-${crypto.randomUUID()}`;

function Form({ presets }: { presets: Preset[] }) {
  const ids = [useId(), useId(), useId(), useId(), useId()];
  const [inputType, setInputType] = useState<"brief" | "raw_script">("brief");
  const [presetKey, setPresetKey] = useState(presets[0]?.preset_key ?? "");
  const [mode, setMode] = useState<string | null>(null);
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
  const skillItems: ProductionSkill[] = skills.data ?? [];
  const selectedSkill = skillItems.find((item) => item.name === skill);

  const chosenMode = mode ?? "automatic";

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (sending) return;
    const data = new FormData(event.currentTarget);
    const overrides: Record<string, unknown> = {};
    for (const [name, , kind] of ADVANCED) {
      const value = data.get(name);
      if (typeof value === "string" && value.trim()) overrides[name] = kind === "number" ? Number(value) : value.trim();
    }
    const category = String(data.get("category") ?? "").trim();
    if (category) overrides.content_category = category;
    const language = data.get("language");
    setSending(true);
    setError(undefined);
    try {
      const style = data.get("style");
      if (style && style !== "auto") overrides.visual_style = style;
      if (skill !== "auto") overrides.production_skill = skill;
      const body: Schemas["StudioRequestV1"] = {
        input_type: inputType,
        input_text: String(data.get("input_text") ?? "").trim(),
        preset_key: presetKey,
        // Optional fields are omitted, never null: the contract rejects an explicit null.
        ...(typeof language === "string" && language ? { language } : {}),
        mode: chosenMode as "automatic" | "assisted" | "manual",
        ...(Object.keys(overrides).length ? { overrides } : {}),
      };
      if (!plan || plan.blockers.length) {
        setPlan(await unwrap(api.POST("/v1/owner/studio/preflight", { body })));
        return;
      }
      const reply = await unwrap(
        api.POST("/v1/owner/studio/requests", {
          params: { header: { "idempotency-key": key.current } },
          body,
        }),
      );
      setPlan(undefined);
      setAccepted(reply);
      key.current = newKey();
    } catch (failure) {
      setPlan(undefined);
      setError(failure as Error);
    } finally {
      setSending(false);
    }
  };

  if (accepted) {
    return (
      <div className="panel" role="status">
        <h2>{translate("Permintaan diterima")}</h2>
        <p>
          {translate("Studio menulis naskah pertama. Video muncul di daftar setelah naskahnya selesai")}
          {accepted.video_id ? translate(", dan sudah bisa dibuka.") : "."}
        </p>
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
              placeholder={translate(placeholder)}
              aria-describedby={`${ids[1]}-help`}
            />
          </div>
          <div className="field">
            <label htmlFor={ids[2]}>{translate("Preset")}</label>
            <NativeSelect id={ids[2]} value={presetKey} onChange={(e) => setPresetKey(e.target.value)}>
              {presets.map((item) => (
                <option key={item.preset_key} value={item.preset_key}>
                  {item.title}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">{translate("Menentukan brand dan format.")}</span>
          </div>
          <div className="field">
            <label htmlFor={ids[3]}>{translate("Bahasa")}</label>
            <NativeSelect id={ids[3]} name="language" defaultValue="">
              {LANGUAGES.map(([value, text]) => (
                <option key={value} value={value}>
                  {translate(text)}
                </option>
              ))}
            </NativeSelect>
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
        </div>
        <div className="field">
          <label htmlFor={ids[0] + "-category"}>{translate("Kategori konten (opsional)")}</label>
          <Input
            id={ids[0] + "-category"}
            name="category"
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
              <option key={item.name} value={item.name} disabled={!item.available}>
                {item.name}
                {item.available ? "" : translate(" (tidak tersedia)")}
              </option>
            ))}
          </NativeSelect>
          <span className="muted">
            {selectedSkill
              ? `${selectedSkill.description} ${translate("Gaya yang cocok:")} ${selectedSkill.compatible_styles.join(", ")}`
              : translate("Ikuti alur bawaan Studio (video-write).")}
          </span>
          {skills.error && <Failure error={skills.error} />}
        </div>
        <VisualStyles key={presetKey} styles={styles} />
        <details className="advanced rounded-lg border border-input px-4">
          <summary>{translate("Pengaturan lanjutan")}</summary>
          <p className="muted">{translate("Kosongkan kolom yang tidak ingin diubah.")}</p>
          <div className="fields">
            {ADVANCED.map(([name, text, kind]) => (
              <div className={kind === "textarea" ? "field wide" : "field"} key={name}>
                <label htmlFor={`${ids[0]}-${name}`}>{translate(text)}</label>
                {kind === "textarea" ? (
                  <Textarea id={`${ids[0]}-${name}`} name={name} rows={3} />
                ) : (
                  <Input id={`${ids[0]}-${name}`} name={name} type={kind} min={kind === "number" ? 5 : undefined} />
                )}
              </div>
            ))}
          </div>
        </details>
      </fieldset>
      {plan && (
        <section role="status">
          <h2>{translate("Rencana produksi")}</h2>
          <p>{styles[plan.style] ?? plan.style} · {plan.width}×{plan.height} · {translate("{seconds} detik", { seconds: plan.seconds })} · {plan.language}</p>
          {plan.skill && <p>{translate("Skill yang dikenali:")} <code>{plan.skill}</code></p>}
          {plan.blockers.length > 0 && (
            <div className="failure" role="alert">
              <h3>{translate("Produksi terhalang")}</h3>
              {plan.blockers.map((message, i) => <p key={i}>{message}</p>)}
            </div>
          )}
        </section>
      )}
      {error && <Failure error={error} />}
      <div className="actions">
        <Button type="submit" disabled={sending || !presetKey}>
          {sending ? translate("Memproses…") : plan && !plan.blockers.length ? translate("Buat Video") : translate("Periksa produksi")}
        </Button>
      </div>
    </form>
  );
}

function ChasePreview() {
  const [poll, setPoll] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<Error>();
  const path = "/v1/owner/studio/chase-preview";
  const status = useResource(useCallback(async () => {
    const value = await unwrap(api.GET(path));
    setPoll(Boolean(value.state && !["SUCCEEDED", "CANCELLED", "FAILED"].includes(value.state)));
    return value;
  }, []), poll);
  const preview = status.data;
  if (!preview?.enabled) return null;

  async function start() {
    setSending(true);
    setError(undefined);
    try {
      await unwrap(api.POST(path));
      setPoll(true);
      status.reload();
    } catch (err) {
      setError(err as Error);
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="panel" aria-label={translate("Uji animasi Danau Toba")}>
      <h2>{translate("Legenda Danau Toba")}</h2>
      <p>{translate("Legenda Indonesia · Pratinjau pengembangan sekitar satu menit.")}</p>
      {preview.artifact_id && (
        <video controls playsInline width="270" className="max-w-full"
          aria-label={translate("Pratinjau Legenda Danau Toba")} src={contentUrl(preview.artifact_id)} />
      )}
      <p role="status">{poll ? translate("Menyiapkan suara dan merender animasi…") :
        preview.reason ? translate("Proses berhenti ({reason}).", { reason: preview.reason }) :
        !preview.available ? translate("Periksa kesiapan paket, alur kerja, dan worker.") : null}</p>
      {error && <Failure error={error} />}
      {status.error && <Failure error={status.error} />}
      <div className="actions">
        <Button disabled={sending || poll || !preview.available} onClick={start}>{translate("Buat Video")}</Button>
        {!poll && !preview.available && <Button onClick={status.reload}>{translate("Periksa lagi")}</Button>}
      </div>
    </section>
  );
}

export function StudioCreate() {
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
    false,
  );
  return (
    <>
      <ChasePreview />
      <Loaded resource={presets} what={translate("preset")}>
        {(items) =>
          items.length === 0 ? (
            <p className="empty">{translate("Belum ada preset aktif. Sinkronkan preset dari repositori editorial.")}</p>
          ) : (
            <Form presets={items} />
          )
        }
      </Loaded>
    </>
  );
}
