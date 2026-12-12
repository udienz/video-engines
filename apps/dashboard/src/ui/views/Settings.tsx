import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { api, unwrap, type Schemas } from "../../api/client";
import { size } from "../format";
import { parseHash, useResource, useRoute, type Resource } from "../hooks";
import { Icon } from "../icons";
import { Failure, Loaded } from "../parts";
import { applyTheme, THEMES, useTheme, type Theme } from "../theme";
import { CredentialCard, Destinations, SETTINGS_FORM, SettingField } from "./Configuration";
import { ImageRouterTest } from "./ImageRouterTest";
import { NotificationTest } from "./NotificationTest";
import { SectionCard } from "./SectionCard";
import { StudioSchedules } from "./StudioSchedules";

const TABS = [
  ["intake", "Intake", "inbox"],
  ["notifikasi", "Notifikasi", "bell"],
  ["publikasi", "Publikasi", "publish"],
  ["produksi", "Produksi", "clapper"],
  ["cadangan", "Cadangan", "archive"],
  ["lanjutan", "Lanjutan", "sliders"],
] as const;
type Tab = (typeof TABS)[number][0];

/** Where each setting group and credential lives. Anything new from the API lands in "Lanjutan". */
const GROUP_TAB: Record<string, Tab> = {
  Intake: "intake",
  Notifikasi: "notifikasi",
  Publikasi: "publikasi",
  "Studio: Produksi": "produksi",
};
const CREDENTIAL_TAB: Record<string, Tab> = {
  "notify.telegram_bot_token": "notifikasi",
  "notify.webhook_url": "notifikasi",
  "youtube.client_id": "publikasi",
  "youtube.client_secret": "publikasi",
  "backup.restic_password": "cadangan",
  "studio.image_api_key": "produksi",
};
const GROUP_CARD: Record<string, [string, string, string]> = {
  Intake: ["inbox", "Workflow Intake", "Workflow yang dijalankan paket editorial yang diterima."],
  Notifikasi: ["bell", "Tujuan notifikasi", "Penerima pesan dan alamat yang ditautkan di dalamnya."],
  Publikasi: ["publish", "Bawaan upload", "Berlaku untuk semua tujuan YouTube."],
  "Studio: Produksi": [
    "clapper",
    "Produksi video Studio",
    "Router dan model gambar AI, renderer, dan suara. Berlaku untuk task Studio berikutnya.",
  ],
  Eksekusi: ["sliders", "Eksekusi", "Cara task dijalankan. Nilai awal cukup untuk pemakaian biasa."],
  "Batas waktu": ["clock", "Batas waktu per kelas task", "Task yang melewatinya dihentikan."],
};
/** The execution values shown at once; the rest of the group is folded away. */
const COMMON = new Set([
  "exec.max_executions",
  "exec.backoff_base_seconds",
  "exec.backoff_cap_seconds",
  "exec.lease_seconds",
]);

const THEME_LABELS: Record<Theme, string> = { auto: "Otomatis", light: "Siang", dark: "Malam" };

function Appearance() {
  const { theme } = useTheme();
  return (
    <SectionCard icon="sun" title="Tampilan" note="Pilihan ini hanya berlaku di browser ini.">
      <div role="group" aria-label="Tema" className="segmented">
        {THEMES.map((value) => (
          <Button
            key={value}
            variant={theme === value ? "default" : "outline"}
            aria-pressed={theme === value}
            onClick={() => applyTheme(value)}
          >
            {THEME_LABELS[value]}
          </Button>
        ))}
      </div>
      <p className="muted m-0">Otomatis mengikuti pengaturan siang atau malam di perangkat.</p>
    </SectionCard>
  );
}

function ServerValues() {
  const settings = useResource(useCallback(() => unwrap(api.GET("/v1/owner/settings")), []), false);
  return (
    <SectionCard icon="server" title="Nilai server" note="Hanya dibaca, dari konfigurasi server.">
      <Loaded resource={settings} what="nilai server">
        {(value) => (
          <dl className="facts">
            <dt>Penyedia penyimpanan</dt>
            <dd>{value.storage_provider}</dd>
            <dt>Ukuran artifact maksimum</dt>
            <dd>{size(value.max_artifact_bytes)}</dd>
            <dt>Masa sesi login</dt>
            <dd>{Math.round(value.session_seconds / 3600)} jam</dd>
          </dl>
        )}
      </Loaded>
    </SectionCard>
  );
}

/** The keys the intake can start: workflows with a published version. */
function usePublishedWorkflows() {
  return useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/workflows")).then((items) =>
          items.filter((item) => item.active_version_id != null).map((item) => item.key),
        ),
      [],
    ),
    false,
  );
}

type Item = Schemas["ManagedSetting"];

/** Settings with a fixed list of values: offered as a dropdown. */
const FIXED_CHOICES: Record<string, string[]> = {
  "studio.image.strategy": ["ai_first", "stock_first"],
  "studio.render.renderer": ["hyperframes", "remotion"],
  "studio.tts.engine": ["f5", "libra", "piper"],
  "studio.tts.voice": ["nina", "sofia", "aliya", "maya", "omar", "jon", "bob", "sam"],
};
const fixed = (values: string[]): Resource<string[]> => ({ data: values, error: undefined, reload: () => {} });

export function Settings() {
  const part = useRoute()[1] ?? "";
  const tab: Tab = part.startsWith("oauth-")
    ? "publikasi"
    : (TABS.find(([id]) => id === part)?.[0] ?? "intake");
  const managed = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/managed-settings")), []),
    false,
  );
  const credentials = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/credentials")), []),
    false,
  );
  const workflows = usePublishedWorkflows();
  // The models the image router listed in the last connection test, for the model field.
  const [imageModels, setImageModels] = useState<string[]>();
  // Edits wait here, across tabs, until the save bar sends them.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, Error>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  const items = managed.data ?? [];
  const tabOf = (item: Item) => GROUP_TAB[item.group] ?? "lanjutan";
  const dirty = items.filter(
    (item) => drafts[item.key] !== undefined && drafts[item.key].trim() !== (item.stored ?? ""),
  );
  const here = dirty.filter((item) => tabOf(item) === tab);
  const unsaved = dirty.length > 0;

  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  // Leaving through a link of the app does not unload the page, so ask here and go back if declined.
  useEffect(() => {
    if (!unsaved) return;
    const guard = (event: HashChangeEvent) => {
      if (!event.oldURL || parseHash(window.location.hash).path[0] === "pengaturan") return;
      if (!window.confirm("Ada perubahan yang belum disimpan. Tinggalkan Pengaturan tanpa menyimpan?")) {
        window.location.replace(event.oldURL);
      }
    };
    window.addEventListener("hashchange", guard);
    return () => window.removeEventListener("hashchange", guard);
  }, [unsaved]);

  const without = <T,>(record: Record<string, T>, keys: string[]) =>
    Object.fromEntries(Object.entries(record).filter(([key]) => !keys.includes(key)));

  /** Send one value; null returns to the server's. Reports whether the API took it. */
  async function send(key: string, value: string | null) {
    try {
      await unwrap(
        api.PUT("/v1/owner/managed-settings/{key}", {
          params: { path: { key } },
          body: { value },
        }),
      );
      setDrafts((old) => without(old, [key]));
      setErrors((old) => without(old, [key]));
      return true;
    } catch (caught) {
      setErrors((old) => ({ ...old, [key]: caught as Error }));
      return false;
    }
  }

  async function write(changes: [string, string | null][]) {
    setBusy(true);
    setSaved(false);
    let all = true;
    // One at a time: a refused value stays on screen with its reason, the others are kept.
    for (const [key, value] of changes) all = (await send(key, value)) && all;
    managed.reload();
    setSaved(all);
    setBusy(false);
  }

  function discard() {
    const keys = here.map((item) => item.key);
    setDrafts((old) => without(old, keys));
    setErrors((old) => without(old, keys));
  }

  const field = (item: Item) => (
    <SettingField
      key={item.key}
      item={item}
      value={drafts[item.key] ?? item.stored ?? ""}
      choices={
        item.key.startsWith("intake.")
          ? workflows
          : FIXED_CHOICES[item.key]
            ? fixed(FIXED_CHOICES[item.key])
            : item.key === "studio.image.model" && imageModels
              ? fixed(imageModels)
              : undefined
      }
      busy={busy}
      error={errors[item.key]}
      onChange={(value) => {
        setSaved(false);
        setDrafts((old) => ({ ...old, [item.key]: value }));
      }}
      useServerValue={() => void write([[item.key, null]])}
    />
  );

  function group(name: string) {
    const own = items.filter((item) => item.group === name);
    const [icon, title, note] = GROUP_CARD[name] ?? ["sliders", name, ""];
    const folded = name === "Eksekusi" ? own.filter((item) => !COMMON.has(item.key)) : [];
    const shown = own.filter((item) => !folded.includes(item));
    return (
      <SectionCard key={name} icon={icon} title={title} note={note}>
        <div className={cn(own.length > 2 && "grid gap-x-5 md:grid-cols-2")}>{shown.map(field)}</div>
        {folded.length > 0 && (
          <details className="mt-3">
            <summary className="font-bold">Penjadwalan dan worker ({folded.length} nilai)</summary>
            <div className="mt-2 grid gap-x-5 md:grid-cols-2">{folded.map(field)}</div>
          </details>
        )}
      </SectionCard>
    );
  }

  const groups = [...new Set(items.filter((item) => tabOf(item) === tab).map((item) => item.group))];
  const secrets = (credentials.data ?? []).filter(
    (item) => (CREDENTIAL_TAB[item.name] ?? "lanjutan") === tab,
  );
  const cards = secrets.map((item) => (
    <CredentialCard key={item.name} item={item} reload={credentials.reload} />
  ));
  const failed = [managed, credentials].filter((resource) => resource.error);

  return (
    <>
      <nav
        aria-label="Bagian pengaturan"
        className="panel flex flex-wrap gap-x-2 p-0 px-3"
      >
        {TABS.map(([id, label, icon]) => (
          <a
            key={id}
            href={`#/pengaturan/${id}`}
            aria-current={tab === id ? "page" : undefined}
            className={cn(
              "flex min-h-14 items-center gap-2.5 border-b-3 px-4 font-bold no-underline",
              tab === id ? "border-link text-link" : "border-transparent text-foreground",
            )}
          >
            <Icon name={icon} size={19} />
            {label}
            {dirty.some((item) => tabOf(item) === id) && (
              <span className="dot text-warn">
                <span className="sr-only">, belum disimpan</span>
              </span>
            )}
          </a>
        ))}
      </nav>

      {failed.map((resource, index) => (
        <div key={index} className="mb-3">
          <Failure error={resource.error!} />
          <Button variant="outline" onClick={resource.reload}>
            Coba lagi
          </Button>
        </div>
      ))}
      {(!managed.data || !credentials.data) && failed.length === 0 && (
        <p className="loading" role="status">
          Memuat pengaturan…
        </p>
      )}

      {tab === "publikasi" && (
        <>
          {cards}
          <Destinations />
          <StudioSchedules />
        </>
      )}
      {tab === "produksi" && (
        <>
          {cards}
          <ImageRouterTest onModels={setImageModels} />
        </>
      )}
      {tab === "notifikasi" && cards}
      {tab === "notifikasi" && <NotificationTest />}
      {tab === "lanjutan" && <Appearance />}
      {groups.map(group)}
      {tab === "cadangan" && (
        <>
          {cards}
          <div className="panel border-warn-border! bg-warn-surface! flex gap-3">
            <Icon name="warning" size={22} />
            <div>
              <p>
                <strong>Uji password baru ke repository sebelum mengganti.</strong>{" "}
                <code>make restic-password</code> menimpa berkas lama tanpa memeriksanya.
              </p>
              <p className="m-0">
                Simpan juga salinan di password manager. Kalau database hilang, salinan itu
                satu-satunya cara memulihkan backup.
              </p>
            </div>
          </div>
        </>
      )}
      {tab === "lanjutan" && (
        <>
          {cards}
          <ServerValues />
        </>
      )}

      {items.some((item) => tabOf(item) === tab) && (
        <form
          id={SETTINGS_FORM}
          className="sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center justify-end gap-3 border-t bg-background px-1 py-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (busy || !here.length) return;
            void write(here.map((item) => [item.key, drafts[item.key].trim() || null]));
          }}
        >
          <p
            className={cn("m-0 mr-auto text-sm max-sm:basis-full", saved && !here.length && "text-good font-bold")}
            role="status"
          >
            {busy
              ? "Menyimpan…"
              : here.length
                ? `${here.length} perubahan belum disimpan`
                : saved
                  ? "Tersimpan."
                  : "Belum ada perubahan"}
          </p>
          <Button
            variant="outline"
            className="max-sm:flex-1"
            disabled={busy || !here.length}
            onClick={discard}
          >
            <Icon name="undo" size={16} /> Buang perubahan
          </Button>
          <Button type="submit" className="max-sm:flex-1" disabled={busy || !here.length}>
            <Icon name="save" size={16} /> Simpan perubahan
          </Button>
        </form>
      )}
    </>
  );
}
