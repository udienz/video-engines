import { useCallback, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { Failure, Loaded } from "../parts";
import { INPUT_TYPES, MODES, MODE_KEYS } from "../studioLabels";

type Preset = Schemas["PresetView"];

const LANGUAGES: [string, string][] = [
  ["", "Ikuti preset"],
  ["id-ID", "Indonesia"],
  ["en-US", "Inggris"],
];

const ADVANCED = [
  ["target_duration_seconds", "Durasi target (detik)", "number"],
  ["audience", "Target audiens", "text"],
  ["editorial_direction", "Arahan editorial", "text"],
  ["references", "Referensi", "text"],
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
  const preset = presets.find((item) => item.preset_key === presetKey);
  const styles = preset?.visual_styles ?? {};
  const key = useRef(newKey());
  const [label, help, placeholder] = INPUT_TYPES[inputType];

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
        <h2>Permintaan diterima</h2>
        <p>
          Studio menulis naskah pertama. Video muncul di daftar setelah naskahnya selesai
          {accepted.video_id ? ", dan sudah bisa dibuka." : "."}
        </p>
        <div className="actions">
          <Button asChild>
            <a href={accepted.video_id ? `#/studio/${encodeURIComponent(accepted.video_id)}` : "#/studio"}>
              {accepted.video_id ? "Buka Video" : "Ke daftar Video"}
            </a>
          </Button>
          <Button variant="outline" type="button" onClick={() => setAccepted(undefined)}>
            Buat Video lain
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
            <label htmlFor={ids[0]}>Jenis masukan</label>
            <NativeSelect
              id={ids[0]}
              value={inputType}
              onChange={(e) => setInputType(e.target.value as "brief" | "raw_script")}
            >
              {Object.entries(INPUT_TYPES).map(([value, [text]]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="field wide">
            <label htmlFor={ids[1]}>{label}</label>
            <span className="muted" id={`${ids[1]}-help`}>
              {help}
            </span>
            <Textarea
              id={ids[1]}
              name="input_text"
              required
              minLength={3}
              rows={8}
              placeholder={placeholder}
              aria-describedby={`${ids[1]}-help`}
            />
          </div>
          <div className="field">
            <label htmlFor={ids[2]}>Preset</label>
            <NativeSelect id={ids[2]} value={presetKey} onChange={(e) => setPresetKey(e.target.value)}>
              {presets.map((item) => (
                <option key={item.preset_key} value={item.preset_key}>
                  {item.title}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">Menentukan brand dan format.</span>
          </div>
          <div className="field">
            <label htmlFor={ids[3]}>Bahasa</label>
            <NativeSelect id={ids[3]} name="language" defaultValue="">
              {LANGUAGES.map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="field">
            <label htmlFor={ids[4]}>Mode</label>
            <NativeSelect id={ids[4]} value={chosenMode} onChange={(e) => setMode(e.target.value)}>
              {MODE_KEYS.map((value) => (
                <option key={value} value={value}>
                  {MODES[value][0]}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">{MODES[chosenMode]?.[1]}</span>
          </div>
        </div>
        <div className="field">
          <label htmlFor={ids[0] + "-category"}>Kategori konten (opsional)</label>
          <Input id={ids[0] + "-category"} name="category" placeholder="Misalnya legenda Indonesia atau sains" />
        </div>
        <fieldset className="fields">
          <legend>Gaya visual</legend>
          {Object.entries(styles).map(([value, title]) => (
            <label className="visual-option" key={value}>
              <input type="radio" name="style" value={value} defaultChecked={value === "auto"} />
              <span>{title}</span>
            </label>
          ))}
        </fieldset>
        <details className="advanced">
          <summary>Pengaturan lanjutan</summary>
          <div className="fields">
            {ADVANCED.map(([name, text, kind]) => (
              <div className="field" key={name}>
                <label htmlFor={`${ids[0]}-${name}`}>{text}</label>
                <input id={`${ids[0]}-${name}`} name={name} type={kind} min={kind === "number" ? 5 : undefined} />
              </div>
            ))}
          </div>
        </details>
      </fieldset>
      {plan && (
        <section role="status">
          <h2>Rencana produksi</h2>
          <p>{styles[plan.style] ?? plan.style} · {plan.width}×{plan.height} · {plan.seconds} detik · {plan.language}</p>
          {plan.skill && <p>Skill yang dikenali: <code>{plan.skill}</code></p>}
          {plan.blockers.map((message, i) => <p key={i}>{message}</p>)}
        </section>
      )}
      {error && <Failure error={error} />}
      <div className="actions">
        <Button type="submit" disabled={sending || !presetKey}>
          {sending ? "Memproses…" : plan && !plan.blockers.length ? "Buat Video" : "Periksa produksi"}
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
    <section className="panel" aria-label="Uji animasi Timun Mas">
      <h2>Timun Mas dan Buto Ijo · Uji animasi</h2>
      <p>Uji pengembangan ini memakai adegan pengejaran sekitar 10 detik dengan naskah tetap.</p>
      {preview.artifact_id && (
        <video controls playsInline width="270" className="max-w-full"
          aria-label="Timun Mas berlari dikejar Buto Ijo" src={contentUrl(preview.artifact_id)} />
      )}
      <p role="status">{poll ? "Menyiapkan suara dan merender animasi…" :
        preview.reason ? `Proses berhenti (${preview.reason}).` :
        !preview.available ? "Periksa kesiapan paket, alur kerja, dan worker." : null}</p>
      {error && <Failure error={error} />}
      {status.error && <Failure error={status.error} />}
      <div className="actions">
        <Button disabled={sending || poll || !preview.available} onClick={start}>Buat cuplikan Timun Mas</Button>
        {!poll && !preview.available && <Button onClick={status.reload}>Periksa lagi</Button>}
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
      <Loaded resource={presets} what="preset">
        {(items) =>
          items.length === 0 ? (
            <p className="empty">Belum ada preset aktif. Sinkronkan preset dari repositori editorial.</p>
          ) : (
            <Form presets={items} />
          )
        }
      </Loaded>
    </>
  );
}
