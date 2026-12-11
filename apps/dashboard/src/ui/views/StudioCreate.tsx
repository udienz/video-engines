import { useCallback, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap, type Schemas } from "../../api/client";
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
  const key = useRef(newKey());
  const [label, help, placeholder] = INPUT_TYPES[inputType];

  const preset = presets.find((item) => item.preset_key === presetKey);
  const presetMode = typeof preset?.defaults.gate_policy === "string" ? preset.defaults.gate_policy : "assisted";
  const chosenMode = mode ?? presetMode;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (sending) return;
    const data = new FormData(event.currentTarget);
    const overrides: Record<string, unknown> = {};
    for (const [name, , kind] of ADVANCED) {
      const value = data.get(name);
      if (typeof value === "string" && value.trim()) overrides[name] = kind === "number" ? Number(value) : value.trim();
    }
    const language = data.get("language");
    setSending(true);
    setError(undefined);
    try {
      const reply = await unwrap(
        api.POST("/v1/owner/studio/requests", {
          params: { header: { "idempotency-key": key.current } },
          body: {
            input_type: inputType,
            input_text: String(data.get("input_text") ?? "").trim(),
            preset_key: presetKey,
            language: typeof language === "string" && language ? language : null,
            mode: chosenMode as "automatic" | "assisted" | "manual",
            overrides: Object.keys(overrides).length ? overrides : null,
          },
        }),
      );
      setAccepted(reply);
      key.current = newKey();
    } catch (failure) {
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
    <form className="panel" onSubmit={submit} aria-busy={sending}>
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
          <span className="muted">Menentukan brand, format, dan mode bawaan.</span>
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
      {error && <Failure error={error} />}
      <div className="actions">
        <Button type="submit" disabled={sending || !presetKey}>
          {sending ? "Mengirim…" : "Buat Video"}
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
    <Loaded resource={presets} what="preset">
      {(items) =>
        items.length === 0 ? (
          <p className="empty">Belum ada preset aktif. Sinkronkan preset dari repositori editorial.</p>
        ) : (
          <Form presets={items} />
        )
      }
    </Loaded>
  );
}
