import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource, useReturnFocus, useRoute, type Resource } from "../hooks";
import { translate } from "../i18n";
import { Icon, TelegramMark, YouTubeMark } from "../icons";
import { choiceLabel, credentialText, settingHelp, settingText } from "../labels";
import { focusesByItself } from "../media";
import { Badge, Code, Failure, Loaded } from "../parts";
import { UnsavedNote, useUnsaved } from "../unsaved";
import { SectionCard } from "./SectionCard";
import { CATEGORIES, playlistId } from "./youtubeChoices";
import {
  ZernioApiError,
  checkZernioProfiles,
  getZernioStatus,
  type ZernioCheck,
  type ZernioStatus,
} from "./zernioApi";
import {
  ZERNIO_CHANGED,
  ZERNIO_CONNECT_SECTION_ID,
  ZERNIO_SELECT_DESTINATION,
} from "./zernioConnect";
import { tiktokReadiness } from "./zernioReadiness";

type Destination = Schemas["DestinationOut"];

const PLATFORMS: Record<string, string> = { youtube: "YouTube", instagram: "Instagram Reels", tiktok: "TikTok" };

/** Run a write, then reload. The error stays on screen until the next attempt. */
function useAction(done: () => void) {
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);
  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(undefined);
    try {
      await action();
      done();
      return true;
    } catch (caught) {
      setError(caught as Error);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { run, busy, error, reset: () => setError(undefined) };
}

/** A write-only field: the value is sent once and never shown again. */
function SecretForm({
  label,
  present,
  consequence,
  save,
  clear,
}: {
  label: string;
  present: boolean;
  consequence: string;
  save: (value: string) => Promise<unknown>;
  clear: () => Promise<unknown>;
}) {
  const [value, setValue] = useState("");
  const [open, setOpen] = useState(false);
  const field = useId();
  const { run, busy, error, reset } = useAction(() => setOpen(false));
  const trigger = useReturnFocus(open);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (await run(() => save(value.trim()))) setValue("");
  }

  function close() {
    setOpen(false);
    reset();
  }

  if (!open) {
    return (
      <>
        <Button
          ref={trigger}
          variant="outline"
          aria-label={translate("{action} {label}", {
            action: present ? translate("Ganti") : translate("Isi"),
            label,
          })}
          onClick={() => setOpen(true)}
        >
          <Icon name="pencil" size={16} /> {present ? translate("Ganti") : translate("Isi")}
        </Button>
        {present && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="danger" aria-label={translate("Hapus {label}", { label })} disabled={busy}>
                <Icon name="trash" size={16} /> {translate("Hapus…")}
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>{translate("Hapus {label}?", { label })}</AlertDialogTitle>
                <AlertDialogDescription>
                  {consequence} {translate("Nilai yang dihapus tidak bisa dikembalikan.")}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel className="min-h-11">{translate("Batal")}</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={() => void run(clear)}>
                  <Icon name="trash" size={16} /> {translate("Hapus")}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        )}
        {error && (
          <>
            <Failure error={error} />
            <p className="muted basis-full">
              {translate("Nilai belum terhapus. Coba lagi dengan tombol Hapus.")}
            </p>
          </>
        )}
      </>
    );
  }
  return (
    <form className="reason w-full" onSubmit={submit} onKeyDown={(e) => e.key === "Escape" && close()}>
      <label htmlFor={field}>{label}</label>
      <Input
        id={field}
        name="secret"
        type="password"
        autoComplete="new-password"
        spellCheck={false}
        autoFocus={focusesByItself()}
        required
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      <Button type="submit" disabled={busy}>
        {busy ? translate("Menyimpan…") : translate("Simpan")}
      </Button>
      <Button variant="outline" type="button" onClick={close}>
        {translate("Batal")}
      </Button>
      <p className="muted basis-full">
        {translate("Nilai ini tidak akan ditampilkan lagi setelah disimpan.")}
      </p>
      {error && <Failure error={error} onRetry={() => void submit()} />}
    </form>
  );
}

/** A row with a mark, a name, its state, and what can be done with it. */
function ItemRow({
  mark,
  title,
  badge,
  note,
  actions,
}: {
  mark: ReactNode;
  title: ReactNode;
  badge: ReactNode;
  note: ReactNode;
  actions: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-4">
      <span className="grid size-12 flex-none place-items-center rounded-xl bg-accent text-link">
        {mark}
      </span>
      <div className="min-w-0 flex-1 basis-56">
        <div className="m-0 flex flex-wrap items-center gap-2.5">
          <h3 className="m-0 min-w-0 text-lg font-bold wrap-anywhere">{title}</h3>
          {badge}
        </div>
        <p className="muted m-0 break-words">{note}</p>
      </div>
      <div className="flex flex-wrap gap-2.5 max-sm:w-full">{actions}</div>
    </div>
  );
}

function NewDestination({ done }: { done: () => void }) {
  const [form, setForm] = useState({ id: "", platform: "", brand_id: "", label: "" });
  const options = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []),
    false,
  );
  const presets = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/presets")), []),
    false,
  );
  const brands = [...new Set((presets.data ?? []).map((item) => item.brand_id))];
  const platforms = options.data?.publishing_platforms ?? [];
  const platform = form.platform || platforms[0] || "";
  const ids = { id: useId(), platform: useId(), brand: useId(), label: useId() };
  const [added, setAdded] = useState(false);
  const { run, busy, error } = useAction(done);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    setAdded(false);
    if (!platforms.includes(platform)) return;
    const { brand_id, ...rest } = form;
    const body = {
      ...rest,
      platform: platform as Destination["platform"],
      ...(brand_id ? { brand_id } : {}),
    };
    if (await run(() => unwrap(api.POST("/v1/owner/destinations", { body })))) {
      setForm({ id: "", platform: form.platform, brand_id: "", label: "" });
      setAdded(true);
    }
  }

  return (
    <details className="mt-3">
      <summary className="font-bold">
        <Icon name="plus" size={18} /> {translate("Tambah tujuan")}
      </summary>
      <form onSubmit={submit} aria-label={translate("Tambah tujuan")}>
        <div className="fields">
          <div className="field">
            <label htmlFor={ids.id}>ID</label>
            <Input
              id={ids.id}
              name="id"
              autoComplete="off"
              spellCheck={false}
              required
              pattern="[a-z][a-z0-9_\-]{0,62}"
              title={translate("Huruf kecil, angka, - dan _")}
              value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })}
            />
            <span className="muted">
              {translate("Huruf kecil, angka, - dan _, misalnya youtube-science.")}
            </span>
          </div>
          <div className="field">
            <label htmlFor={ids.platform}>{translate("Platform")}</label>
            <NativeSelect
              id={ids.platform}
              value={platform}
              disabled={!platforms.length}
              onChange={(e) => setForm({ ...form, platform: e.target.value })}
            >
              {!platforms.length && <option value="">{translate("Platform belum tersedia")}</option>}
              {platforms.map((value) => (
                <option key={value} value={value}>
                  {PLATFORMS[value] ?? value}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="field">
            <label htmlFor={ids.brand}>{translate("Menerima video dari")}</label>
            <NativeSelect
              id={ids.brand}
              value={form.brand_id}
              onChange={(e) => setForm({ ...form, brand_id: e.target.value })}
            >
              <option value="">{translate("Semua format")}</option>
              {brands.map((brand) => (
                <option key={brand} value={brand}>
                  {translate("Hanya brand {brand}", { brand })}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">
              {translate("Pilih satu brand bila Anda punya kanal terpisah. Brand yang punya kanal sendiri tidak masuk ke kanal ini.")}
            </span>
            {presets.error && <Failure error={presets.error} onRetry={presets.reload} />}
          </div>
          <div className="field">
            <label htmlFor={ids.label}>{translate("Nama tampilan")}</label>
            <Input
              id={ids.label}
              name="label"
              autoComplete="off"
              required
              maxLength={80}
              value={form.label}
              onChange={(e) => setForm({ ...form, label: e.target.value })}
            />
          </div>
        </div>
        {options.error && <Failure error={options.error} onRetry={options.reload} />}
        <Button type="submit" disabled={busy || !platforms.includes(platform)}>
          {busy ? translate("Menambahkan…") : translate("Tambah")}
        </Button>
        <p className="muted m-0 mt-2" role="status">
          {added ? translate("Tujuan ditambahkan.") : ""}
        </p>
        {error && <Failure error={error} onRetry={() => void submit()} />}
      </form>
    </details>
  );
}

const DEFAULT_FLAGS = [
  ["embeddable", "Boleh di-embed"],
  ["public_stats_viewable", "Statistik publik terlihat"],
  ["contains_synthetic_media", "Memuat media sintetis (AI)"],
  ["made_for_kids", "Dibuat untuk anak"],
  ["notify_subscribers", "Beri tahu pelanggan"],
  ["thumbnail", "Pasang thumbnail"],
] as const;
const DEFAULT_TEXTS = ["license", "category_id", "playlist_id"];
// Instagram takes none of the YouTube fields.
const REEL_FLAGS = [
  ["share_to_feed", "Tampilkan juga di feed"],
  ["contains_synthetic_media", "Memuat media sintetis (AI)"],
] as const;

const asText = (value: string | boolean | number | undefined) =>
  value === undefined ? "" : typeof value === "boolean" ? (value ? "ya" : "tidak") : String(value);

/** Values for what the editorial handoff leaves empty. A field left blank here is not sent. */
function DefaultsForm({ item, reload }: { item: Destination; reload: () => void }) {
  const reel = item.platform === "instagram";
  const flags = reel ? REEL_FLAGS : DEFAULT_FLAGS;
  const keys = reel
    ? [...REEL_FLAGS.map(([key]) => key), "thumb_offset_ms"]
    : [...DEFAULT_TEXTS, ...DEFAULT_FLAGS.map(([key]) => key)];
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(keys.map((key) => [key, asText(item.defaults[key])])),
  );
  const limits = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []),
    false,
  );
  const prefix = useId();
  const [saved, setSaved] = useState(false);
  const { run, busy, error } = useAction(reload);
  const edit = (key: string, value: string) => {
    setSaved(false);
    setValues({ ...values, [key]: value });
  };
  async function submit() {
    setSaved(false);
    const ok = await run(() =>
      unwrap(
        api.PATCH("/v1/owner/destinations/{destination_id}", {
          params: { path: { destination_id: item.id } },
          body: { defaults: body },
        }),
      ),
    );
    setSaved(ok);
  }
  const changed = Object.entries(values).some(([key, value]) => value !== asText(item.defaults[key]));
  useUnsaved(changed && !saved);
  const discard = () => {
    setValues(Object.fromEntries(Object.keys(values).map((key) => [key, asText(item.defaults[key])])));
  };
  const body = Object.fromEntries(
    Object.entries(values).map(([key, value]) => [
      key,
      value === ""
        ? null
        : key === "thumb_offset_ms"
          ? Number(value)
          : DEFAULT_TEXTS.includes(key)
            ? value
            : value === "ya",
    ]),
  );
  return (
    <div className="border-t pt-3">
      <h3 className="mt-0">{translate("Default upload")}</h3>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <p className="muted">
          {translate(
            "Dipakai bila handoff editorial tidak mengisi field itu. Kosong berarti tidak dikirim, jadi platform memakai defaultnya sendiri.",
          )}
        </p>
        <div className="fields">
          {reel ? (
            <div className="field">
              <label htmlFor={`${prefix}-cover`}>{translate("Frame sampul (milidetik dari awal)")}</label>
              <Input
                id={`${prefix}-cover`}
                type="number"
                inputMode="numeric"
                step={1}
                min={limits.data?.thumb_offset_min_ms}
                max={limits.data?.thumb_offset_max_ms}
                value={values.thumb_offset_ms}
                onChange={(e) => edit("thumb_offset_ms", e.target.value)}
              />
            </div>
          ) : (
            <>
              <div className="field">
                <label htmlFor={`${prefix}-license`}>{translate("Lisensi")}</label>
                <NativeSelect
                  id={`${prefix}-license`}
                  value={values.license}
                  onChange={(e) => edit("license", e.target.value)}
                >
                  <option value="">{translate("Tidak dikirim")}</option>
                  <option value="standard">{translate("Standar platform")}</option>
                  <option value="creative_commons">Creative Commons</option>
                </NativeSelect>
              </div>
              <div className="field">
                <label htmlFor={`${prefix}-category`}>{translate("Kategori")}</label>
                <NativeSelect
                  id={`${prefix}-category`}
                  value={values.category_id}
                  onChange={(e) => edit("category_id", e.target.value)}
                >
                  <option value="">{translate("Tidak dikirim")}</option>
                  {CATEGORIES.map(([value, label]) => (
                    <option key={value} value={value}>
                      {translate(label)}
                    </option>
                  ))}
                </NativeSelect>
              </div>
              <div className="field">
                <label htmlFor={`${prefix}-playlist`}>{translate("Playlist (ID atau tautan)")}</label>
                <Input
                  id={`${prefix}-playlist`}
                  autoComplete="off"
                  spellCheck={false}
                  value={values.playlist_id}
                  onChange={(e) => edit("playlist_id", playlistId(e.target.value))}
                />
              </div>
            </>
          )}
          {flags.map(([key, label]) => (
            <div className="field" key={key}>
              <label htmlFor={`${prefix}-${key}`}>{translate(label)}</label>
              <NativeSelect
                id={`${prefix}-${key}`}
                value={values[key]}
                onChange={(e) => edit(key, e.target.value)}
              >
                {/* Instagram shows a Reel in the feed unless told otherwise. */}
                <option value="">{key === "share_to_feed" ? translate("Ya (bawaan)") : translate("Tidak dikirim")}</option>
                <option value="ya">{translate("Ya")}</option>
                <option value="tidak">{translate("Tidak")}</option>
              </NativeSelect>
            </div>
          ))}
        </div>
        <Button type="submit" variant="outline" disabled={busy}>
          {busy ? translate("Menyimpan…") : translate("Simpan default {id}", { id: item.id })}
        </Button>
        {changed && !saved && (
          <Button type="button" variant="outline" className="ml-2" onClick={discard}>
            {translate("Buang perubahan")}
          </Button>
        )}
        <UnsavedNote show={changed && !saved} />
        <p className="muted m-0 mt-2" role="status">
          {saved ? translate("Tersimpan.") : ""}
        </p>
        {error && <Failure error={error} onRetry={() => void submit()} />}
      </form>
    </div>
  );
}

function ConnectButton({ item }: { item: Destination }) {
  const { run, busy, error } = useAction(() => undefined);
  if (item.platform !== "youtube") return null;
  const connect = async () => {
    const reply = await unwrap(
      api.POST("/v1/owner/destinations/{destination_id}/connect", {
        params: { path: { destination_id: item.id } },
      }),
    );
    window.location.assign(reply.authorization_url);
  };
  return (
    <>
      <Button
        variant="outline"
        aria-label={translate("Sambungkan {destination} ke Google", { destination: item.id })}
        disabled={busy}
        onClick={() => void run(connect)}
      >
        <Icon name="link" size={16} /> {translate("Sambungkan")}
      </Button>
      {error && <Failure error={error} onRetry={() => void run(connect)} />}
    </>
  );
}

/** Which shared login a destination publishes through. */
function AccountSelect({ item, reload }: { item: Destination; reload: () => void }) {
  const id = useId();
  const accounts = useResource(useCallback(() => unwrap(api.GET("/v1/owner/publishing-accounts")), []), false);
  const { run, busy, error } = useAction(reload);
  const own = (accounts.data ?? []).filter((account) => account.platform === item.platform);
  return (
    <div className="field basis-full">
      <label htmlFor={id}>{translate("Akun publikasi")}</label>
      <NativeSelect
        id={id}
        value={item.account_id ?? ""}
        disabled={busy || own.length === 0}
        onChange={(e) =>
          void run(() =>
            unwrap(
              api.PATCH("/v1/owner/destinations/{destination_id}", {
                params: { path: { destination_id: item.id } },
                body: { account_id: e.target.value },
              }),
            ),
          )
        }
      >
        <option value="" disabled>
          {own.length ? translate("Pilih akun…") : translate("Tambahkan akun di Akun publikasi bersama")}
        </option>
        {own.map((account) => (
          <option key={account.id} value={account.id}>
            {account.label}
            {account.handle ? ` (@${account.handle})` : ""}
          </option>
        ))}
      </NativeSelect>
      {accounts.error && <Failure error={accounts.error} onRetry={accounts.reload} />}
      {error && <Failure error={error} />}
    </div>
  );
}

function zernioProblem(caught: unknown): string {
  if (caught instanceof ZernioApiError) return `${caught.message} (${caught.code})`;
  return caught instanceof Error ? caught.message : String(caught);
}

/**
 * The Zernio state of one TikTok destination. An open card reads the stored binding and then runs
 * the read-only check by itself; a change in the Zernio section drops what is shown here, also
 * while the card is closed, so an old success never outlives the key or binding it was about.
 */
function useTikTokZernio(item: Destination, open: boolean) {
  const [status, setStatus] = useState<ZernioStatus | null>(null);
  const [check, setCheck] = useState<ZernioCheck | null>(null);
  const [failure, setFailure] = useState("");
  const [turn, setTurn] = useState(0);
  const active = item.platform === "tiktok";

  const refresh = useCallback(() => {
    setStatus(null);
    setCheck(null);
    setFailure("");
    setTurn((value) => value + 1);
  }, []);

  useEffect(() => {
    if (!active || !open) return;
    let alive = true;
    const failed = (caught: unknown) => {
      if (!alive) return;
      setCheck(null);
      setFailure(zernioProblem(caught));
    };
    getZernioStatus(item.id).then((state) => {
      if (!alive) return;
      setStatus(state);
      const bound = (state.bindings ?? []).some((row) => row.destination_id === item.id);
      if (!state.key?.configured || !bound) {
        setCheck(null);
        return;
      }
      checkZernioProfiles(item.id).then((data) => {
        if (!alive) return;
        setCheck(data);
        setFailure("");
      }, failed);
    }, failed);
    return () => {
      alive = false;
    };
  }, [active, item.id, open, turn]);

  useEffect(() => {
    if (!active) return;
    const changed = (event: Event) => {
      const destination = (event as CustomEvent<string | null>).detail;
      if (!destination || destination === item.id) refresh();
    };
    window.addEventListener(ZERNIO_CHANGED, changed);
    return () => window.removeEventListener(ZERNIO_CHANGED, changed);
  }, [active, item.id, refresh]);

  const binding = status?.bindings?.find((row) => row.destination_id === item.id) ?? null;
  const keyConfigured = Boolean(status?.key?.configured);
  const checking = open && !failure && !check && (status === null || (keyConfigured && binding !== null));
  const readiness = tiktokReadiness({
    enabled: item.enabled,
    // Until the status is read, the destination list says whether both key and account are there.
    keyConfigured: status ? keyConfigured : true,
    bound: status ? binding !== null : true,
    check,
    failed: failure !== "",
    checking,
  });
  return { status, binding, keyConfigured, check, checking, failure, readiness, refresh };
}

/** The TikTok card body: the Zernio account and its live state instead of a credential form. */
function TikTokZernioSummary({
  item,
  zernio,
}: {
  item: Destination;
  zernio: ReturnType<typeof useTikTokZernio>;
}) {
  const { status, binding, keyConfigured, check, checking, failure, readiness, refresh } = zernio;
  const account =
    (check?.accounts ?? []).find(
      (row) => row.id === binding?.account_id && row.profile_id === binding?.profile_id,
    ) ?? null;
  const username = account?.username ?? null;
  const connected = Boolean(binding && check?.binding_valid && check.connection_valid);
  const handle = username ? `@${username}` : binding ? binding.account_id : translate("Belum dipilih");

  const manageAccount = () => {
    window.dispatchEvent(new CustomEvent(ZERNIO_SELECT_DESTINATION, { detail: item.id }));
    const target = document.getElementById(ZERNIO_CONNECT_SECTION_ID);
    target?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    target?.focus?.();
  };

  return (
    <div className="basis-full grid gap-2">
      <p className="m-0 font-bold">
        {PLATFORMS[item.platform] ?? item.platform} — {handle}
      </p>
      {status !== null && !binding && (
        <p className="m-0" role="status">
          {translate("Pilih akun TikTok dari Zernio")}
        </p>
      )}
      {status === null && !failure && (
        <p className="muted m-0" role="status">
          {translate("Memuat status Zernio…")}
        </p>
      )}
      {status !== null && (
        <dl className="facts m-0">
        <dt>{translate("Penyedia")}</dt>
        <dd>Zernio</dd>
        <dt>{translate("Akun")}</dt>
        <dd>
          {username ? (
            `@${username}`
          ) : binding ? (
            <code>{binding.account_id}</code>
          ) : (
            translate("Belum dipilih")
          )}
        </dd>
        <dt>{translate("Koneksi")}</dt>
        <dd>
          {connected
            ? translate("Terhubung")
            : check
              ? translate("Belum terhubung")
              : failure
                ? translate("Pemeriksaan gagal")
                : checking
                  ? translate("Memeriksa koneksi…")
                  : translate("Belum diperiksa")}
        </dd>
        <dt>{translate("Binding")}</dt>
        <dd>{binding ? translate("Terkonfigurasi") : translate("Belum diatur")}</dd>
        <dt>{translate("Tujuan")}</dt>
        <dd>{item.enabled ? translate("Aktif") : translate("Nonaktif")}</dd>
        <dt>{translate("Publikasi")}</dt>
        <dd>
          {readiness.label}
          {readiness.reason && ` · ${readiness.reason}`}
        </dd>
      </dl>
      )}
      {status !== null && !keyConfigured && (
        <p className="muted m-0 text-sm">
          {translate("API key Zernio belum tersimpan; simpan dulu di bagian Koneksi TikTok (Zernio).")}
        </p>
      )}
      <div className="actions mt-0">
        <Button
          type="button"
          variant="outline"
          disabled={checking || (status !== null && (!keyConfigured || !binding))}
          onClick={refresh}
        >
          {translate("Periksa koneksi")}
        </Button>
        <Button type="button" variant="outline" onClick={manageAccount}>
          {translate("Kelola akun")}
        </Button>
        <span className="muted text-sm">
          {translate(
            "Periksa koneksi hanya membaca profil dan akun terverifikasi; Kelola akun membuka pilihan akun TikTok di Zernio.",
          )}
        </span>
      </div>
      {failure && (
        <p className="failure m-0" role="alert">
          {failure}
        </p>
      )}
    </div>
  );
}

function DestinationCard({ item, reload }: { item: Destination; reload: () => void }) {
  const { run, busy, error } = useAction(reload);
  const [open, setOpen] = useState(false);
  const zernio = useTikTokZernio(item, open);
  const panel = useId();
  return (
    <article className="rounded-xl bg-muted p-3.5" aria-label={translate("Tujuan {id}", { id: item.id })}>
      <ItemRow
        mark={item.platform === "youtube" ? <YouTubeMark /> : <Icon name="publish" />}
        title={item.label}
        badge={
          item.platform !== "tiktok" || item.readiness === "disabled" || item.readiness === "credential_rejected" ? (
            <Badge value={item.readiness} />
          ) : item.readiness === "credential_missing" ? (
            <Badge value="zernio_not_connected" />
          ) : (
            <span className={`badge ${zernio.readiness.ready ? "good" : "warn"}`}>
              {zernio.readiness.label}
            </span>
          )
        }
        note={
          <>
            {PLATFORMS[item.platform] ?? item.platform},{" "}
            {item.serves_every_brand ? translate("semua format") : <>{translate("brand")} <Code>{item.brand_id}</Code></>},{" "}
            {translate("ID")} <Code>{item.id}</Code>
          </>
        }
        actions={
          <Button
            variant="outline"
            className="max-sm:flex-1"
            aria-label={translate("{action} {id}", {
              action: open ? translate("Tutup") : translate("Kelola"),
              id: item.id,
            })}
            aria-expanded={open}
            aria-controls={panel}
            onClick={() => setOpen(!open)}
          >
            {open ? translate("Tutup") : translate("Kelola")}
          </Button>
        }
      />
      {open && (
        <div id={panel} className="mt-3 rounded-lg bg-card p-3.5">
          {item.platform === "tiktok" ? (
            <>
              <div className="actions mt-0 mb-3">
                <Button
                  variant="outline"
                  aria-label={translate("{action} {id}", {
                    action: item.enabled ? translate("Nonaktifkan") : translate("Aktifkan"),
                    id: item.id,
                  })}
                  disabled={busy}
                  onClick={() =>
                    void run(() =>
                      unwrap(
                        api.PATCH("/v1/owner/destinations/{destination_id}", {
                          params: { path: { destination_id: item.id } },
                          body: { enabled: !item.enabled },
                        }),
                      ),
                    )
                  }
                >
                  {item.enabled ? translate("Nonaktifkan") : translate("Aktifkan")}
                </Button>
                {!item.enabled && (
                  <Button
                    variant="outline"
                    aria-label={translate("Hapus {id}", { id: item.id })}
                    disabled={busy}
                    onClick={() => {
                      if (
                        window.confirm(
                          translate("Hapus tujuan {id}? Riwayat publikasi tetap tersimpan.", { id: item.id }),
                        )
                      ) {
                        void run(() =>
                          unwrap(
                            api.DELETE("/v1/owner/destinations/{destination_id}", {
                              params: { path: { destination_id: item.id } },
                            }),
                          ),
                        );
                      }
                    }}
                  >
                    {translate("Hapus")}
                  </Button>
                )}
              </div>
              <TikTokZernioSummary item={item} zernio={zernio} />
            </>
          ) : (
            <>
              <div className="actions mt-0 mb-3">
                <ConnectButton item={item} />
                <Button
                  variant="outline"
                  aria-label={translate("{action} {id}", {
                    action: item.enabled ? translate("Nonaktifkan") : translate("Aktifkan"),
                    id: item.id,
                  })}
                  disabled={busy}
                  onClick={() =>
                    void run(() =>
                      unwrap(
                        api.PATCH("/v1/owner/destinations/{destination_id}", {
                          params: { path: { destination_id: item.id } },
                          body: { enabled: !item.enabled },
                        }),
                      ),
                    )
                  }
                >
                  {item.enabled ? translate("Nonaktifkan") : translate("Aktifkan")}
                </Button>
                {!item.enabled && (
                  <Button
                    variant="outline"
                    aria-label={translate("Hapus {id}", { id: item.id })}
                    disabled={busy}
                    onClick={() => {
                      if (
                        window.confirm(
                          translate("Hapus tujuan {id}? Riwayat publikasi tetap tersimpan.", { id: item.id }),
                        )
                      ) {
                        void run(() =>
                          unwrap(
                            api.DELETE("/v1/owner/destinations/{destination_id}", {
                              params: { path: { destination_id: item.id } },
                            }),
                          ),
                        );
                      }
                    }}
                  >
                    {translate("Hapus")}
                  </Button>
                )}
                {item.platform === "youtube" && (
                  <Button
                    variant="outline"
                    aria-pressed={item.auto_private}
                    aria-label={translate("{action} unggah otomatis private {destination}", {
                      action: item.auto_private ? translate("Matikan") : translate("Nyalakan"),
                      destination: item.id,
                    })}
                    disabled={busy}
                    onClick={() =>
                      void run(() =>
                        unwrap(
                          api.PATCH("/v1/owner/destinations/{destination_id}", {
                            params: { path: { destination_id: item.id } },
                            body: { auto_private: !item.auto_private },
                          }),
                        ),
                      )
                    }
                  >
                    {item.auto_private ? translate("Matikan unggah otomatis") : translate("Nyalakan unggah otomatis")}
                  </Button>
                )}
                {item.platform === "youtube" && !item.auto_private && (
                  <p className="basis-full text-sm">
                    {translate(
                      "Setelah video lolos pemeriksaan, pilih: unggah otomatis sebagai private (tekan Nyalakan unggah otomatis), atau tunggu persetujuan Anda untuk tiap video (pilihan sekarang). Anda bisa mengubahnya kapan saja. Video buatan Studio tetap menunggu tombol terbitkan dari Anda.",
                    )}
                  </p>
                )}
                {item.auto_private && (
                  <p className="basis-full text-sm" role="note">
                    {translate(
                      "Video yang lolos pemeriksaan diunggah otomatis sebagai private, tanpa persetujuan per video. Publik, tidak terdaftar, dan terjadwal tetap lewat persetujuan Anda. Video buatan Studio tetap menunggu tombol terbitkan dari Anda.",
                    )}
                  </p>
                )}
                {item.platform === "instagram" ? (
                  <AccountSelect item={item} reload={reload} />
                ) : (
                  <SecretForm
                    label={translate("kredensial {destination}", { destination: item.id })}
                    present={item.credential_updated_at != null}
                    consequence={translate(
                      "Upload ke {destination} akan gagal sampai tujuan ini disambungkan lagi.",
                      { destination: item.label },
                    )}
                    save={(value) =>
                      unwrap(
                        api.PUT("/v1/owner/destinations/{destination_id}/credential", {
                          params: { path: { destination_id: item.id } },
                          body: { value },
                        }),
                      ).then(reload)
                    }
                    clear={() =>
                      unwrap(
                        api.DELETE("/v1/owner/destinations/{destination_id}/credential", {
                          params: { path: { destination_id: item.id } },
                        }),
                      ).then(reload)
                    }
                  />
                )}
              </div>
              <DefaultsForm item={item} reload={reload} />
            </>
          )}
          {error && <Failure error={error} />}
        </div>
      )}
    </article>
  );
}

const CONNECT_RESULT: Record<string, [string, "good" | "bad"]> = {
  "oauth-berhasil": ["Akun tersambung. Kredensial sudah tersimpan.", "good"],
  "oauth-gagal": ["Penyambungan gagal atau kedaluwarsa. Coba lagi dari awal.", "bad"],
  "oauth-ditolak": ["Izin di platform tidak diberikan, jadi tidak ada yang disimpan.", "bad"],
};

export function Destinations({ list }: { list: Resource<Destination[]> }) {
  const outcome = CONNECT_RESULT[useRoute()[1] ?? ""];
  const vault = useResource(useCallback(() => unwrap(api.GET("/v1/owner/vault")), []), false);
  return (
    <SectionCard
      icon="link"
      title={translate("Tujuan publikasi")}
      note={translate(
        "Satu tujuan per platform dan brand. Persetujuan butuh tujuan yang aktif dan punya kredensial.",
      )}
    >
      {outcome && (
        <p className={outcome[1] === "good" ? "text-good font-bold" : "failure"} role="status">
          {translate(outcome[0])}
        </p>
      )}
      {vault.data && !vault.data.available && (
        <p className="failure" role="alert">
          {translate("Kunci enkripsi belum dipasang di server")} (<code>ve_credential_key</code>),{" "}
          {translate("jadi kredensial belum bisa disimpan. Jalankan")} <code>make secrets</code>{" "}
          {translate("lalu mulai ulang layanan.")}
        </p>
      )}
      <Loaded resource={list} what={translate("tujuan")}>
        {(items) => (
          <>
            {items.length === 0 ? (
              <p className="empty">{translate("Belum ada tujuan. Tambahkan satu di bawah.")}</p>
            ) : (
              <div className="grid gap-2.5">
                {items.map((item) => (
                  <DestinationCard key={item.id} item={item} reload={list.reload} />
                ))}
              </div>
            )}
            <NewDestination done={list.reload} />
          </>
        )}
      </Loaded>
    </SectionCard>
  );
}

const FRESHNESS: Record<string, [string, string]> = {
  current: ["Terbaru", "good"],
  stale: ["Kedaluwarsa: nilai berubah sesudahnya", "warn"],
  never: ["Belum", "warn"],
};

function Copies({ item, reload }: { item: Schemas["CredentialState"]; reload: () => void }) {
  const { run, busy, error } = useAction(reload);
  if (!item.present || item.file_copy == null || item.outside_copy == null) return null;
  const [fileText, fileTone] = FRESHNESS[item.file_copy] ?? ["", "plain"];
  const [outsideText, outsideTone] = FRESHNESS[item.outside_copy] ?? ["", "plain"];
  return (
    <div className="mt-4 border-t pt-3">
      <p>
        {translate("Salinan file di server:")} <span className={`badge ${fileTone}`}>{translate(fileText)}</span>.{" "}
        {translate("Tulis dengan")} <code>make restic-password</code>.
      </p>
      <p>
        {translate("Salinan di luar server:")}{" "}
        <span className={`badge ${outsideTone}`}>{translate(outsideText)}</span>
      </p>
      <Button
        variant="outline"
        className="h-auto whitespace-normal"
        disabled={busy}
        onClick={() =>
          void run(() =>
            unwrap(
              api.POST("/v1/owner/credentials/{name}/confirm", {
                params: { path: { name: item.name } },
              }),
            ),
          )
        }
      >
        {translate("Saya sudah menyimpan salinan di luar server")}
      </Button>
      {error && <Failure error={error} />}
    </div>
  );
}

/** What each credential is for, and what stops working without it. */
const CREDENTIALS: Record<string, [ReactNode, string, string]> = {
  "notify.telegram_bot_token": [
    <TelegramMark />,
    "Bot yang mengirim pesan saat task tertahan atau upload gagal.",
    "Pesan Telegram berhenti terkirim.",
  ],
  "notify.webhook_url": [
    <Icon name="link" />,
    "Alamat lain yang menerima notifikasi yang sama.",
    "Notifikasi webhook berhenti terkirim.",
  ],
  "youtube.client_id": [
    <YouTubeMark />,
    "Pengenal aplikasi untuk login Google.",
    "Tujuan YouTube tidak bisa disambungkan atau mengunggah sampai diisi lagi.",
  ],
  "youtube.client_secret": [
    <YouTubeMark />,
    "Kredensial OAuth untuk mengunggah video ke YouTube.",
    "Upload ke YouTube akan gagal sampai diisi lagi.",
  ],
  "meta.app_id": [
    <Icon name="key" />,
    "App ID dari aplikasi Meta Anda, untuk login Instagram.",
    "Akun Instagram tidak bisa disambungkan sampai diisi lagi.",
  ],
  "meta.app_secret": [
    <Icon name="key" />,
    "App Secret dari aplikasi Meta yang sama.",
    "Unggahan ke Instagram akan gagal sampai diisi lagi.",
  ],
  "meta.login_config_id": [
    <Icon name="key" />,
    "Configuration ID dari Facebook Login for Business.",
    "Akun Instagram tidak bisa disambungkan sampai diisi lagi.",
  ],
  "backup.restic_password": [
    <Icon name="key" />,
    "Password untuk membuka repository backup.",
    "Password hilang dari database; berkas di server tidak ikut terhapus.",
  ],
};

export function CredentialCard({
  item,
  reload,
  embedded = false,
}: {
  item: Schemas["CredentialState"];
  reload: () => void;
  /** Inside the card of the settings it belongs to, instead of a card of its own. */
  embedded?: boolean;
}) {
  const label = credentialText(item.name, item.label);
  const [mark, note, consequence] = CREDENTIALS[item.name] ?? [
    <Icon name="key" />,
    "Hanya ditulis. Setelah disimpan, nilainya tidak bisa dilihat lagi.",
    "Fitur yang memakainya berhenti sampai diisi lagi.",
  ];
  const path = { params: { path: { name: item.name } } };
  return (
    <article className={embedded ? "mt-3 rounded-xl bg-muted p-3.5" : "panel"} aria-label={label}>
      <ItemRow
        mark={mark}
        title={label}
        badge={<Badge value={item.present ? "ready" : "credential_missing"} />}
        note={translate(note)}
        actions={
          <SecretForm
            label={label}
            present={item.present}
            consequence={translate(consequence)}
            save={(value) =>
              unwrap(api.PUT("/v1/owner/credentials/{name}", { ...path, body: { value } })).then(
                reload,
              )
            }
            clear={() => unwrap(api.DELETE("/v1/owner/credentials/{name}", path)).then(reload)}
          />
        }
      />
      <Copies item={item} reload={reload} />
    </article>
  );
}

const PRIVACY: Record<string, string> = { private: "Private", unlisted: "Unlisted", public: "Public" };

/** One managed setting. The value is held by the page until its save bar sends it. */
/** The id of the save bar's form, so Enter in a setting field submits it from outside the form. */
export const SETTINGS_FORM = "settings-form";

/** A setting that takes one of a fixed list: only these values can be picked. */
export type FixedChoices = {
  values: string[];
  /** The first option, for "no value stored here". */
  emptyLabel?: string;
};

export function SettingField({
  item,
  value,
  onChange,
  useServerValue,
  choices,
  fixed,
  numeric,
  busy,
  error,
}: {
  item: Schemas["ManagedSetting"];
  value: string;
  onChange: (value: string) => void;
  useServerValue: () => void;
  choices?: Resource<string[]>;
  fixed?: FixedChoices;
  numeric?: { min: number; max: number };
  busy: boolean;
  error?: Error;
}) {
  const field = useId();
  const [known, hint] = settingText(item.key, item.description, item.hint);
  // The plain title and help come from the server; a key it has none for keeps the dashboard's words.
  const plain = Boolean(item.title) && item.title !== item.description;
  const label = plain ? translate(item.title) + (item.unit ? ` (${translate(item.unit)})` : "") : known;
  const help = plain && item.help ? translate(item.help) : settingHelp(item.key);
  const changed = value.trim() !== (item.stored ?? "");
  const options =
    item.key === "publish.youtube.privacy"
      ? Object.keys(PRIVACY)
      : choices?.data && [...new Set([...choices.data, ...(item.stored ? [item.stored] : [])])];
  // A value that is not in the fixed list (saved before the list existed) is shown, not hidden.
  const invalid = fixed !== undefined && value !== "" && !fixed.values.includes(value);
  const look = changed ? "border-warn-border bg-warn-surface border-2" : undefined;
  const shown = (text: string | null | undefined) =>
    text == null ? translate("(kosong)") : fixed ? choiceLabel(item.key, text) : translate(text);
  return (
    <div className="mb-4 min-w-0 last:mb-0">
      <label htmlFor={field} className="mb-1.5 flex flex-wrap items-center gap-2 font-bold">
        {label}
        {changed && <span className="badge warn">{translate("Diubah")}</span>}
      </label>
      {fixed ? (
        <NativeSelect
          id={field}
          className={look}
          value={value}
          aria-invalid={invalid || undefined}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">
            {fixed.emptyLabel ?? translate("Nilai server: {value}", { value: shown(item.environment) })}
          </option>
          {invalid && (
            <option value={value} disabled>
              {translate("Tidak valid: {value}, pilih ulang", { value })}
            </option>
          )}
          {fixed.values.map((option) => (
            <option key={option} value={option}>
              {choiceLabel(item.key, option)}
            </option>
          ))}
        </NativeSelect>
      ) : options ? (
        <NativeSelect
          id={field}
          className={look}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">
            {translate("Nilai server: {value}", { value: shown(item.environment) })}
          </option>
          {options.map((option) => (
            <option key={option} value={option}>
              {PRIVACY[option] ?? translate(option)}
            </option>
          ))}
        </NativeSelect>
      ) : (
        <Input
          id={field}
          name={item.key}
          form={SETTINGS_FORM}
          className={look}
          value={value}
          type={numeric ? "number" : item.hint === "HH:MM" ? "time" : undefined}
          min={numeric?.min}
          max={numeric?.max}
          step={numeric ? 1 : undefined}
          autoComplete="off"
          spellCheck={false}
          inputMode={numeric ? "numeric" : item.key.startsWith("exec.") ? "decimal" : undefined}
          placeholder={item.environment ?? ""}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      {help && <p className="muted mt-1.5 mb-0 text-sm">{help}</p>}
      <p className="muted mt-1.5 mb-0 flex gap-2 text-sm">
        <Icon name="info" size={16} />
        <span className="min-w-0">
          {translate("Berlaku:")} <code>{shown(item.effective)}</code>
          {item.stored == null
            ? translate(" (dari konfigurasi server)")
            : translate(" (dari dashboard)")}
          {help ? "." : translate(". Isi: {hint}.", { hint: hint ?? "" })}
        </span>
      </p>
      {invalid && item.stored === value && (
        <p className="text-warn m-0 mt-1.5 text-sm font-bold" role="status">
          {translate("Nilai tersimpan {value} tidak valid dan tidak dipakai. Pilih ulang, lalu simpan.", {
            value,
          })}
        </p>
      )}
      {item.stored != null && (
        <Button
          variant="link"
          className="px-0 text-link"
          aria-label={translate("Pakai nilai server untuk {label}", { label })}
          disabled={busy}
          onClick={useServerValue}
        >
          {translate("Pakai nilai server")}
        </Button>
      )}
      {error && <Failure error={error} />}
    </div>
  );
}
