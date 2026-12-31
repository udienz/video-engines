import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { size } from "../format";
import { useLeaveGuard, useResource, useRoute, type Resource } from "../hooks";
import { Icon } from "../icons";
import { choiceLabel, credentialText, settingText } from "../labels";
import { Failure, Loaded } from "../parts";
import { translate, useT } from "../i18n";
import { setLocale, useLocale } from "../preferences";
import { THEMES, useTheme, type Theme } from "../theme";
import { chooseTheme, saveShell, useShell } from "../shellPrefs";
import { SECTIONS } from "../sections";
import { LIMITS_GROUP } from "../visual-assets/Settings";
import { CredentialCard, Destinations, SETTINGS_FORM, SettingField, type FixedChoices } from "./Configuration";
import { PublishingAccounts } from "./PublishingAccounts";
import { AiConnections, ownerOnly } from "./AiConnections";
import { EditorialClients } from "./EditorialClients";
import { NotificationTest } from "./NotificationTest";
import { Security } from "./Security";
import { Users } from "./Users";
import { RendererCapabilities } from "./RendererCapabilities";
import { Skills } from "./Skills";
import { SectionCard } from "./SectionCard";
import { SupportReport } from "./SupportReport";
import { UnsavedForms, type Draft } from "../unsaved";
import type { ImageDrafts } from "./ImageConnection";
import { StudioProfiles } from "./StudioProfiles";
import { StudioSchedules } from "./StudioSchedules";
import { DescriptionFooter } from "./DescriptionFooter";
import { VideoProtection } from "./VideoProtection";
import { VisionConnection, type VisionDraft } from "./VisionConnection";
import { TelegramLink } from "./TelegramLink";

/** The six places a setting lives. Each has one page; the server says which a setting belongs to. */
export const TABS = [
  ["ai", "AI & Biaya", "sliders"],
  ["video", "Video", "clapper"],
  ["suara", "Suara", "language"],
  ["penerbitan", "Penerbitan", "publish"],
  ["notifikasi", "Notifikasi", "bell"],
  ["sistem", "Sistem", "server"],
] as const;
type Tab = (typeof TABS)[number][0];

/** The parts of "Sistem". Each keeps what used to be a tab of its own. */
const SYSTEM_PARTS = [
  ["umum", "Umum"],
  ["akun", "Akun dan keamanan"],
  ["cadangan", "Cadangan"],
  ["skill", "Skill"],
  ["integrasi", "Integrasi"],
] as const;
type SystemPart = (typeof SYSTEM_PARTS)[number][0];

/** Addresses from before the six pages still open: bookmarks, links in notifications and the docs. */
const OLD_ADDRESS: Record<string, [Tab, SystemPart?]> = {
  intake: ["sistem", "integrasi"],
  publikasi: ["penerbitan"],
  proteksi: ["video"],
  produksi: ["video"],
  skill: ["sistem", "skill"],
  cadangan: ["sistem", "cadangan"],
  keamanan: ["sistem", "akun"],
  pengguna: ["sistem", "akun"],
  lanjutan: ["sistem", "umum"],
};

/** Where each credential lives. Anything new from the API lands in "Sistem". */
const CREDENTIAL_TAB: Record<string, Tab> = {
  "notify.telegram_bot_token": "notifikasi",
  "notify.webhook_url": "notifikasi",
  "youtube.client_id": "penerbitan",
  "youtube.client_secret": "penerbitan",
  "meta.app_id": "penerbitan",
  "meta.app_secret": "penerbitan",
  "meta.login_config_id": "penerbitan",
  "backup.restic_password": "sistem",
  "visual.acquire_router_api_key": "ai",
  "visual.smithsonian_api_key": "ai",
  "visual.sketchfab_api_token": "ai",
  "footage.pexels_api_key": "video",
  "footage.pixabay_api_key": "video",
};
/** Edited as one connection in "Koneksi AI", never as a loose field or a loose key. */
const IMAGE_CONNECTION = new Set([
  "studio.image.base_url",
  "studio.image.model",
  "studio.image.fallback_base_url",
  "studio.image.fallback_model",
  "studio.image_api_key",
  "studio.image_fallback_api_key",
]);
/** The acquisition router from before the shared chat router; unused once that one is set. */
const OLD_ROUTER = new Set([
  "visual.acquire.router_base_url",
  "visual.acquire.router_model",
  "visual.acquire_router_api_key",
]);
/** The card of each page: its mark, heading and the one line that says what it holds. */
const CATEGORY_CARD: Record<Tab, [string, string, string]> = {
  ai: ["sliders", "Penyedia AI dan batasnya", "Penyedia AI yang menulis naskah dan membuat gambar, serta batas pemakaiannya."],
  video: ["clapper", "Nilai awal video", "Berlaku untuk setiap video baru. Tetap bisa diubah per video."],
  suara: ["language", "Suara narator", "Semua narasi memakai Libra."],
  penerbitan: ["publish", "Bawaan unggah", "Tujuan video dan siapa yang bisa melihatnya."],
  notifikasi: ["bell", "Kapan Anda diberi tahu", "Pesan dikirim lewat Telegram."],
  sistem: ["server", "Sistem", "Akun, cadangan, pembaruan, dan bantuan."],
};

/** Theme names and locale names come from the catalogs, so both languages cover them. */
const THEME_LABEL: Record<Theme, string> = {
  auto: "Otomatis",
  light: "Siang",
  dark: "Malam",
};
const LOCALE_LABEL: Record<string, string> = {
  en: "English",
  id: "Bahasa Indonesia",
};

function Language() {
  const t = useT();
  const locale = useLocale();
  const [error, setError] = useState<string | undefined>();
  const preferences = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/preferences")), []),
    false,
  );
  // The options come from the server, so the selector cannot offer a value it would refuse.
  const options = preferences.data?.options ?? [];
  async function choose(value: string) {
    try {
      const saved = await unwrap(api.PUT("/v1/owner/preferences", { body: { locale: value } }));
      setLocale(saved.locale);
      setError(undefined);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : t("Bahasa tidak tersimpan. Coba lagi."));
    }
  }
  return (
    <div className="stack">
      <div role="group" aria-label={t("Bahasa")} className="segmented">
        {options.map((value) => (
          <Button
            key={value}
            variant={locale === value ? "default" : "outline"}
            aria-pressed={locale === value}
            onClick={() => choose(value)}
          >
            {LOCALE_LABEL[value] ? t(LOCALE_LABEL[value]) : value}
          </Button>
        ))}
      </div>
      <p className="muted m-0">{t("Tersimpan di akun Anda, jadi berlaku juga di browser dan perangkat lain.")}</p>
      {error ? <p className="error m-0">{error}</p> : null}
    </div>
  );
}

/** Which entries the sidebar shows. Settings is not listed: it is the way back. */
function MenuChoice() {
  const t = useT();
  const shell = useShell();
  const hidden = new Set(shell.hidden_menu);
  const toggle = (id: string) => {
    const next = new Set(hidden);
    if (!next.delete(id)) next.add(id);
    saveShell({ hidden_menu: [...next] as NonNullable<Schemas["ShellPatch"]["hidden_menu"]> });
  };
  return (
    <div className="stack">
      <fieldset className="m-0 grid gap-x-4 border-0 p-0 sm:grid-cols-2 lg:grid-cols-3">
        <legend className="sr-only">{t("Menu yang ditampilkan")}</legend>
        {SECTIONS.filter(([id]) => shell.hideable?.includes(id)).map(([id, label]) => (
          <label key={id} className="flex min-h-11 items-center gap-2.5">
            <input type="checkbox" className="size-5" checked={!hidden.has(id)} onChange={() => toggle(id)} />
            {t(label)}
          </label>
        ))}
      </fieldset>
      {hidden.size > 0 && (
        <div className="actions">
          <Button type="button" variant="outline" onClick={() => saveShell({ hidden_menu: [] })}>
            {t("Tampilkan semua menu")}
          </Button>
        </div>
      )}
      {shell.failed && (
        <p className="m-0 font-bold text-warn" role="status">
          {t("Tampilan ini tidak bisa disimpan ke akun Anda.")}
        </p>
      )}
    </div>
  );
}

function Appearance() {
  const t = useT();
  const { theme } = useTheme();
  return (
    <>
    <SectionCard icon="sun" title={t("Tampilan")} note={t("Tersimpan di akun Anda, jadi berlaku juga di browser dan perangkat lain.")}>
      <div role="group" aria-label={t("Tema")} className="segmented">
        {THEMES.map((value) => (
          <Button
            key={value}
            variant={theme === value ? "default" : "outline"}
            aria-pressed={theme === value}
            onClick={() => chooseTheme(value)}
          >
            {t(THEME_LABEL[value])}
          </Button>
        ))}
      </div>
      <p className="muted m-0">{t("Otomatis mengikuti pengaturan siang atau malam di perangkat.")}</p>
    </SectionCard>
    <SectionCard icon="menu" title={t("Menu samping")} note={t("Menu yang disembunyikan tetap bisa dibuka lewat pencarian atau alamatnya.")}>
      <MenuChoice />
    </SectionCard>
    <SectionCard icon="language" title={t("Bahasa")} note={t("Tanggal dan angka mengikuti pilihan ini.")}>
      <Language />
    </SectionCard>
    </>
  );
}

function ServerValues() {
  const t = useT();
  const settings = useResource(useCallback(() => unwrap(api.GET("/v1/owner/settings")), []), false);
  return (
    <SectionCard icon="server" title={t("Nilai server")} note={t("Hanya dibaca, dari konfigurasi server.")}>
      <Loaded resource={settings} what={t("nilai server")}>
        {(value) => (
          <dl className="facts">
            <dt>{t("Penyedia penyimpanan")}</dt>
            <dd>{value.storage_provider}</dd>
            <dt>{t("Ukuran artifact maksimum")}</dt>
            <dd>{size(value.max_artifact_bytes)}</dd>
            <dt>{t("Masa sesi login")}</dt>
            <dd>{t("{count} jam", { count: Math.round(value.session_seconds / 3600) })}</dd>
          </dl>
        )}
      </Loaded>
      <p className="muted text-sm">
        {t("Remotion, yang menggambar video, gratis untuk perorangan dan perusahaan kecil; perusahaan besar perlu lisensi sendiri.")}{" "}
        <a
          href="https://github.com/udienz/video-engines/blob/main/THIRD_PARTY_NOTICES.md"
          target="_blank"
          rel="noreferrer"
        >
          {t("Daftar lisensi komponen pihak ketiga")}
        </a>
      </p>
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

type Options = Schemas["ProductionOptions"];

const ENGINE = "studio.tts.engine";
const MODEL = "studio.tts.model";
const VOICE = "studio.tts.voice";

/** What the voice settings say about the profile they make, or nothing when it can be applied. */
function voiceProblem(get: (key: string) => string, options: Options | undefined) {
  const engine = get(ENGINE);
  if (!engine || !options) return undefined;
  const option = options.voice_engines.find((e) => e.engine === engine);
  if (!option) {
    return translate("Mesin suara {engine} tidak valid dan tidak dipakai. Pilih ulang mesin suara.", {
      engine,
    });
  }
  const name = choiceLabel(ENGINE, engine);
  const model = get(MODEL);
  if (model && model !== option.model) {
    return translate("Model suara {model} bukan model {name}, jadi profil suara belum dipakai. Pilih ulang model.", {
      model,
      name,
    });
  }
  if (option.voices.length && !option.voices.includes(get(VOICE))) {
    return translate(
      "Profil suara {name} belum lengkap: pilih suaranya. Selama belum, profil ini tidak dipakai dan paket memakai suara alur produksi.",
      { name },
    );
  }
  return undefined;
}

/** One destination list for both sections, so the Zernio section always knows the card's target. */
function PublishingDestinations() {
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []), false);
  return (
    <>
      <PublishingAccounts destinations={list} />
      <Destinations list={list} />
    </>
  );
}


export function Settings() {
  const t = useT();
  const route = useRoute();
  const part = route[1] ?? "";
  const old = OLD_ADDRESS[part];
  const tab: Tab = part.startsWith("oauth-")
    ? "penerbitan"
    : (TABS.find(([id]) => id === part)?.[0] ?? old?.[0] ?? "ai");
  const systemPart: SystemPart =
    SYSTEM_PARTS.find(([id]) => part === "sistem" && id === route[2])?.[0] ?? old?.[1] ?? "umum";
  const managed = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/managed-settings")), []),
    false,
  );
  const credentials = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/credentials")), []),
    false,
  );
  const workflows = usePublishedWorkflows();
  // The values the production settings accept, from the API; only the pages that offer them need them.
  const needsOptions = tab === "video" || tab === "suara";
  const options = useResource(
    useCallback(
      async () => (needsOptions ? await unwrap(api.GET("/v1/owner/production-options")) : undefined),
      [needsOptions],
    ),
    false,
  );
  const chat = useResource(
    useCallback(
      async () => (tab === "ai" ? await unwrap(api.GET("/v1/owner/chat-routes")) : undefined),
      [tab],
    ),
    false,
  ) as Resource<Schemas["ChatSettings"]>;
  // Edits wait here, across pages, until the save bar sends them.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, Error>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [query, setQuery] = useState("");
  // The AI connections have their own save buttons; their edits wait here across pages too.
  const [chatDraft, setChatDraft] = useState<Draft<Schemas["RouteInput"][]>>();
  const [imageDrafts, setImageDrafts] = useState<ImageDrafts>({});
  const [visionDraft, setVisionDraft] = useState<Draft<VisionDraft>>();
  const setImageDraft = useCallback(
    (source: keyof ImageDrafts, draft: ImageDrafts[keyof ImageDrafts]) =>
      setImageDrafts((old) => ({ ...old, [source]: draft })),
    [],
  );
  // Forms that lose their input when they leave the screen.
  const [forms, setForms] = useState<ReadonlySet<string>>(new Set());
  const report = useCallback((id: string, changed: boolean) => {
    setForms((old) => {
      if (old.has(id) === changed) return old;
      const next = new Set(old);
      if (changed) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  // The old router is offered only to an owner who has not set the shared one.
  const oldRouter = chat.data?.routes.length === 0;
  // TikTok is published through Zernio only, so the settings of the direct API are not offered.
  const directTikTok = (name: string) => /^(publish\.)?tiktok\./.test(name);
  const visible = (name: string) =>
    !IMAGE_CONNECTION.has(name) && !directTikTok(name) && (oldRouter || !OLD_ROUTER.has(name));
  // Visual Asset Studio edits its limits on its own page.
  const items = (managed.data ?? []).filter(
    (item) => item.group !== LIMITS_GROUP && visible(item.key),
  );
  const tabOf = (item: Item) => item.category;
  const searching = query.trim() !== "";
  const dirty = items.filter(
    (item) => drafts[item.key] !== undefined && drafts[item.key].trim() !== (item.stored ?? ""),
  );
  const here = searching ? dirty : dirty.filter((item) => tabOf(item) === tab);
  const aiUnsaved = [chatDraft, imageDrafts.primary, imageDrafts.fallback, visionDraft].some(
    (draft) => draft && !draft.saved,
  );
  const unsaved = dirty.length > 0 || aiUnsaved || forms.size > 0;
  const mounted = forms.size > 0;

  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  // Leaving through a link of the app does not unload the page, so the router asks here.
  const allowLeaving = useCallback(
    (from: string[], to: string[]) =>
      // Another page keeps the drafts held here; only mounted forms are lost by it.
      (to[0] === "pengaturan" && (!mounted || from[1] === to[1])) ||
      window.confirm(t("Ada perubahan yang belum disimpan. Tinggalkan tanpa menyimpan?")),
    [mounted, t],
  );
  useLeaveGuard(unsaved ? allowLeaving : undefined);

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

  const stored = (key: string) => items.find((item) => item.key === key)?.stored ?? "";
  const current = (key: string) => (drafts[key] ?? stored(key)).trim();
  const engine = current(ENGINE);
  const engineOption = options.data?.voice_engines.find((e) => e.engine === engine);

  /** The values a fixed-list setting offers; while the list loads, only what is already there. */
  function fixedChoices(item: Item): FixedChoices | undefined {
    if (item.allowed_values) return { values: item.allowed_values };
    const list = options.data;
    const known = (values: string[] | undefined): FixedChoices => ({
      values: list ? (values ?? []) : current(item.key) ? [current(item.key)] : [],
    });
    switch (item.key) {
      case "studio.image.strategy":
        return known(list?.image_strategies);
      case "studio.render.renderer":
        return known(list?.renderers);
      case ENGINE:
        return {
          ...known(list?.voice_engines.map((e) => e.engine)),
          emptyLabel: t("Suara alur produksi (bawaan)"),
        };
      case MODEL:
        return known(engineOption ? [engineOption.model] : undefined);
      case VOICE:
        return known(engineOption?.voices);
      default:
        return undefined;
    }
  }

  /** Changing the engine sets what goes with it: its one model, a voice or steps only where used. */
  function withEngine(old: Record<string, string>, next: string) {
    const option = options.data?.voice_engines.find((e) => e.engine === next);
    const was = (key: string) => (old[key] ?? stored(key)).trim();
    return {
      ...old,
      [ENGINE]: next,
      [MODEL]: option?.model ?? "",
      [VOICE]: option?.voices.includes(was(VOICE)) ? was(VOICE) : "",
    };
  }

  const field = (item: Item) => (
    <SettingField
      key={item.key}
      item={item}
      value={drafts[item.key] ?? item.stored ?? ""}
      choices={item.key.startsWith("intake.") ? workflows : undefined}
      fixed={fixedChoices(item)}
      busy={busy}
      error={errors[item.key]}
      onChange={(value) => {
        setSaved(false);
        setDrafts((old) =>
          item.key === ENGINE ? withEngine(old, value) : { ...old, [item.key]: value },
        );
      }}
      useServerValue={() => void write([[item.key, null]])}
    />
  );

  /** A voice field is shown only for the engine that uses it. */
  const applies = (item: Item) =>
    item.key === MODEL
      ? engine !== ""
      : item.key === VOICE
        ? engine === "libra"
        : true;

  /** The settings of a page: the basic ones at once, the rest folded under "Lanjutan". */
  function fieldsCard(
    list: Item[],
    card: [string, string, string],
    extra?: { problem?: string; children?: ReactNode },
  ) {
    const shown = list.filter(applies);
    if (shown.length === 0 && !extra?.children) return null;
    const basic = shown.filter((item) => item.level === "basic");
    const advanced = shown.filter((item) => item.level !== "basic");
    const edited = advanced.some((item) => drafts[item.key] !== undefined);
    const [icon, title, note] = card;
    return (
      <SectionCard icon={icon} title={t(title)} note={t(note)}>
        <div className={cn(basic.length > 2 && "grid gap-x-5 md:grid-cols-2")}>{basic.map(field)}</div>
        {extra?.problem && (
          <p className="text-warn m-0 mt-3 font-bold" role="status">
            {extra.problem}
          </p>
        )}
        {extra?.children}
        {advanced.length > 0 && (
          <details className="mt-3" {...(basic.length === 0 || edited ? { open: true } : {})}>
            <summary className="min-h-11 font-bold">
              {t("Lanjutan ({count})", { count: advanced.length })}
            </summary>
            <div className="mt-2 grid gap-x-5 md:grid-cols-2">{advanced.map(field)}</div>
          </details>
        )}
      </SectionCard>
    );
  }

  const inCategory = (name: Tab) => items.filter((item) => tabOf(item) === name);
  const secretsOf = (name: Tab) =>
    (credentials.data ?? []).filter(
      (item) => (CREDENTIAL_TAB[item.name] ?? "sistem") === name && visible(item.name),
    );
  const cardsOf = (list: typeof credentials.data, embedded = false) =>
    (list ?? []).map((item) => (
      <CredentialCard key={item.name} item={item} reload={credentials.reload} embedded={embedded} />
    ));
  const secrets = secretsOf(tab);
  const cards = cardsOf(secrets);
  // An operator may not read credentials; that is a role, not a failure.
  const failed = [managed, credentials, options].filter(
    (resource) => resource.error && !(resource === credentials && ownerOnly(resource.error)),
  );

  const needle = query.trim().toLowerCase();
  const matches = (item: Item) => {
    const [label] = settingText(item.key, item.description, item.hint);
    const where = TABS.find(([id]) => id === tabOf(item))?.[1] ?? "";
    return [label, item.title, item.help, item.description, item.key, where]
      .join(" ")
      .toLowerCase()
      .includes(needle);
  };
  const found = searching ? items.filter((item) => applies(item) && matches(item)) : [];
  const foundSecrets = searching
    ? (credentials.data ?? []).filter(
        (item) =>
          visible(item.name) &&
          `${credentialText(item.name, item.name)} ${item.name}`.toLowerCase().includes(needle),
      )
    : [];

  const systemItems = inCategory("sistem");
  const body = () => {
    switch (tab) {
      case "ai":
        return (
          <>
            <AiConnections
              chat={chat}
              chatDraft={chatDraft}
              onChatDraft={setChatDraft}
              imageDrafts={imageDrafts}
              onImageDraft={setImageDraft}
            />
            {fieldsCard(inCategory("ai"), CATEGORY_CARD.ai, { children: cards })}
          </>
        );
      case "video":
        return (
          <>
            <StudioProfiles />
            {fieldsCard(inCategory("video"), CATEGORY_CARD.video, {
              children: (
                <>
                  <VisionConnection draft={visionDraft} onDraft={setVisionDraft} />
                  {cards}
                </>
              ),
            })}
            <VideoProtection
              width={Number(current("protection.logo.width_percent")) || undefined}
              opacity={Number(current("protection.logo.opacity")) || undefined}
            />
            <RendererCapabilities />
          </>
        );
      case "suara":
        return fieldsCard(inCategory("suara"), CATEGORY_CARD.suara, {
          problem: voiceProblem(current, options.data),
        });
      case "penerbitan":
        return (
          <>
            {cards}
            {fieldsCard(inCategory("penerbitan"), CATEGORY_CARD.penerbitan)}
            <PublishingDestinations />
            <DescriptionFooter />
            <StudioSchedules />
          </>
        );
      case "notifikasi":
        return (
          <>
            {fieldsCard(inCategory("notifikasi"), CATEGORY_CARD.notifikasi)}
            {cards}
            <NotificationTest />
            <TelegramLink />
          </>
        );
      case "sistem":
        return (
          <>
            <nav aria-label={t("Bagian Sistem")} className="mb-3 flex flex-wrap gap-2">
              {SYSTEM_PARTS.map(([id, label]) => (
                <a
                  key={id}
                  href={`#/pengaturan/sistem/${id}`}
                  aria-current={systemPart === id ? "page" : undefined}
                  className={cn(
                    "flex min-h-11 items-center rounded-lg border px-4 font-bold no-underline",
                    systemPart === id ? "border-link bg-accent text-link" : "text-foreground",
                  )}
                >
                  {t(label)}
                </a>
              ))}
            </nav>
            {systemPart === "umum" && (
              <>
                {fieldsCard(
                  systemItems.filter((item) => item.group !== "Intake"),
                  CATEGORY_CARD.sistem,
                  { children: cardsOf(secrets.filter((item) => item.name !== "backup.restic_password")) },
                )}
                <Appearance />
                <SupportReport />
                <ServerValues />
              </>
            )}
            {systemPart === "akun" && (
              <>
                <Security />
                <Users />
              </>
            )}
            {systemPart === "cadangan" && (
              <>
                {cardsOf(secrets.filter((item) => item.name === "backup.restic_password"))}
                <div className="panel border-warn-border! bg-warn-surface! flex gap-3">
                  <Icon name="warning" size={22} />
                  <div>
                    <p>
                      <strong>{t("Uji password baru ke repository sebelum mengganti.")}</strong>{" "}
                      {t("{command} menimpa berkas lama tanpa memeriksanya.", {
                        command: "make restic-password",
                      })}
                    </p>
                    <p className="m-0">
                      {t(
                        "Simpan juga salinan di password manager. Kalau database hilang, salinan itu satu-satunya cara memulihkan backup.",
                      )}
                    </p>
                  </div>
                </div>
              </>
            )}
            {systemPart === "skill" && <Skills />}
            {systemPart === "integrasi" && (
              <details>
                <summary className="mb-3 cursor-pointer font-bold">
                  {t("Pengirim luar (lanjutan, tidak perlu untuk membuat video di Studio)")}
                </summary>
                {fieldsCard(
                  systemItems.filter((item) => item.group === "Intake"),
                  ["inbox", "Workflow Intake", "Workflow yang dijalankan paket editorial yang diterima."],
                )}
                <EditorialClients />
              </details>
            )}
          </>
        );
    }
  };

  return (
    <UnsavedForms.Provider value={report}>
      <div className="mb-3 max-w-md">
        <label htmlFor="settings-search" className="mb-1.5 block font-bold">
          {t("Cari pengaturan")}
        </label>
        <Input
          id="settings-search"
          type="search"
          value={query}
          autoComplete="off"
          placeholder={t("Misalnya suara, biaya, YouTube")}
          onChange={(event) => setQuery(event.target.value)}
        />
      </div>
      <nav aria-label={translate("Bagian pengaturan")} className="panel flex flex-wrap gap-x-2 p-0 px-3">
        {TABS.map(([id, label, icon]) => (
          <a
            key={id}
            href={`#/pengaturan/${id}`}
            aria-current={tab === id && !searching ? "page" : undefined}
            onClick={() => setQuery("")}
            className={cn(
              "flex min-h-14 items-center gap-2.5 border-b-3 px-4 font-bold no-underline",
              tab === id && !searching ? "border-link text-link" : "border-transparent text-foreground",
            )}
          >
            <Icon name={icon} size={19} />
            {t(label)}
            {(dirty.some((item) => tabOf(item) === id) ||
              (aiUnsaved && (id === "ai" || id === "video")) ||
              (mounted && id === tab)) && (
              <span className="dot text-warn">
                <span className="sr-only">{t(", belum disimpan")}</span>
              </span>
            )}
          </a>
        ))}
      </nav>

      {failed.map((resource, index) => (
        <div key={index} className="mb-3">
          <Failure error={resource.error!} />
          <Button variant="outline" onClick={resource.reload}>
            {t("Coba lagi")}
          </Button>
        </div>
      ))}
      {(!managed.data || (!credentials.data && !credentials.error)) && failed.length === 0 && (
        <p className="loading" role="status">
          {t("Memuat pengaturan…")}
        </p>
      )}

      {searching ? (
        found.length + foundSecrets.length === 0 ? (
          <div className="panel">
            <p className="m-0" role="status">
              {t("Tidak ada pengaturan yang cocok. Coba kata lain.")}
            </p>
          </div>
        ) : (
          <SectionCard icon="search" title={t("Hasil pencarian")} note={t("{count} pengaturan cocok", { count: found.length + foundSecrets.length })}>
            <div className="grid gap-x-5 md:grid-cols-2">{found.map(field)}</div>
            {cardsOf(foundSecrets)}
          </SectionCard>
        )
      ) : (
        body()
      )}

      {(searching
    ? found.length > 0
    : items.some((item) => tabOf(item) === tab) || (aiUnsaved && (tab === "ai" || tab === "video"))) && (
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
              ? t("Menyimpan…")
              : here.length
                ? t("{count} perubahan belum disimpan", { count: here.length })
                : aiUnsaved && (tab === "ai" || tab === "video")
                  ? t("Koneksi AI belum disimpan. Simpan di kartunya.")
                  : saved
                    ? t("Tersimpan.")
                    : t("Belum ada perubahan")}
          </p>
          <Button
            variant="outline"
            className="max-sm:flex-1"
            disabled={busy || !here.length}
            onClick={discard}
          >
            <Icon name="undo" size={16} /> {t("Buang perubahan")}
          </Button>
          <Button type="submit" className="max-sm:flex-1" disabled={busy || !here.length}>
            <Icon name="save" size={16} /> {t("Simpan perubahan")}
          </Button>
        </form>
      )}
    </UnsavedForms.Provider>
  );
}
