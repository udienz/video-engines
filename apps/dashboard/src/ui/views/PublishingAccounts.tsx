/** Shared platform logins: one Instagram account that several brands publish through. */
import { useCallback, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Badge, Code, Confirm, Failure, Loaded } from "../parts";
import { useAct } from "../useAct";
import { PLATFORMS } from "./PublicationTargets";
import { SectionCard } from "./SectionCard";
import { ZernioConnect } from "./zernioConnect";

type Account = Schemas["AccountOut"];

function AccountCard({ account, reload }: { account: Account; reload: () => void }) {
  const { busy, error, run } = useAct(reload);
  const [choices, setChoices] = useState<Schemas["AccountChoice"][]>([]);
  const path = { params: { path: { account_id: account.id } } };
  const connect = () =>
    run(async () => {
      const reply = await unwrap(api.POST("/v1/owner/publishing-accounts/{account_id}/connect", path));
      window.location.assign(reply.authorization_url);
    });
  const check = (remoteId: string | null) =>
    run(async () => {
      const found = await unwrap(
        api.POST("/v1/owner/publishing-accounts/{account_id}/check", {
          ...path,
          body: { remote_id: remoteId },
        }),
      );
      setChoices(found.choices);
    });
  const connected = account.state !== "disconnected";
  const legacyNative = account.platform === "tiktok";
  const permissions = (account.permissions ?? {}) as {
    public?: boolean;
    draft?: boolean;
    max_video_post_duration_sec?: number | null;
  };
  const needsRecovery =
    account.state === "rejected" ||
    account.state === "expired" ||
    (account.state === "ready" && (!permissions.public || !permissions.draft));
  return (
    <article className="rounded-xl bg-muted p-3.5" aria-label={translate("Akun {id}", { id: account.id })}>
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 className="m-0 text-lg font-bold">{account.label}</h3>
        <Badge value={account.state} />
      </div>
      <p className="muted m-0 break-words">
        {PLATFORMS[account.platform] ?? account.platform}, {translate("ID")} <Code>{account.id}</Code>
        {account.handle && <>, @{account.handle}</>}
      </p>
      <p className="muted m-0 break-words">
        {account.destinations.length
          ? translate("Dipakai tujuan: {list}", { list: account.destinations.join(", ") })
          : translate("Belum dipakai tujuan mana pun.")}
      </p>
      {legacyNative && (
        <p className="failure m-0" role="status">
          <strong>{translate("TikTok native dinonaktifkan sementara")}</strong>{" "}
          {translate(
            "Gunakan koneksi TikTok lewat Zernio; tidak ada aktivasi, tes, atau sambung ulang untuk akun native.",
          )}
        </p>
      )}
      {account.platform === "tiktok" && !legacyNative && (
        <p className="muted m-0">
          {translate("Izin kirim:")}{" "}
          <span className={`badge ${permissions.public ? "good" : "warn"}`}>
            {permissions.public ? translate("Publik diizinkan") : translate("Publik belum ada")}
          </span>{" "}
          <span className={`badge ${permissions.draft ? "good" : "warn"}`}>
            {permissions.draft ? translate("Draft diizinkan") : translate("Draft belum ada")}
          </span>
          {typeof permissions.max_video_post_duration_sec === "number" && (
            <>
              {" "}
              {translate("Durasi maksimum {seconds} detik.", {
                seconds: permissions.max_video_post_duration_sec,
              })}
            </>
          )}
        </p>
      )}
      {account.platform === "tiktok" && !legacyNative && needsRecovery && (
        <p className="failure m-0" role="status">
          {translate(
            "Otorisasi TikTok putus atau izin publik/draft belum lengkap. Periksa akun; bila perlu, minta izin di portal TikTok lalu sambungkan ulang.",
          )}{" "}
          <a href="#/pengaturan/publikasi">{translate("Pengaturan → Publikasi")}</a>
        </p>
      )}
      {account.token_expires_at && !legacyNative && (
        <p className="muted m-0">
          {account.state === "expired"
            ? translate("Token sudah berakhir pada {time}. Sambungkan ulang agar bisa terbit lagi.", { time: when(account.token_expires_at) })
            : translate("Token berlaku sampai {time}; sambungkan ulang sebelum itu.", { time: when(account.token_expires_at) })}
        </p>
      )}
      <div className="actions">
        {!legacyNative && (
          <Button
            variant="outline"
            disabled={busy}
            aria-label={translate("Sambungkan akun {id}", { id: account.id })}
            onClick={() => void connect()}
          >
            {connected ? translate("Sambungkan ulang") : translate("Sambungkan")}
          </Button>
        )}
        {!legacyNative && connected && (
          <>
            <Button
              variant="outline"
              disabled={busy}
              aria-label={translate("Periksa akun {id}", { id: account.id })}
              onClick={() => void check(null)}
            >
              {translate("Periksa")}
            </Button>
            <Confirm
              title={translate("Putuskan akun {id}?", { id: account.id })}
              label={translate("Putuskan")}
              destructive
              onConfirm={() =>
                void run(() => unwrap(api.POST("/v1/owner/publishing-accounts/{account_id}/disconnect", path)))
              }
              trigger={
                <Button variant="outline" disabled={busy}>
                  {translate("Putuskan")}
                </Button>
              }
            >
              {account.platform === "tiktok"
                ? translate(
                    "Token dihapus dari sini dan tujuan yang memakainya berhenti siap. Izin dicabut terpisah di TikTok.",
                  )
                : translate(
                    "Token dihapus dari sini dan tujuan yang memakainya berhenti siap. Izin di Facebook dicabut terpisah.",
                  )}
            </Confirm>
          </>
        )}
        {account.destinations.length === 0 && (
          <Confirm
            title={translate("Hapus akun {id}?", { id: account.id })}
            label={translate("Hapus")}
            destructive
            onConfirm={() =>
              void run(() => unwrap(api.DELETE("/v1/owner/publishing-accounts/{account_id}", path)))
            }
            trigger={
              <Button variant="danger" disabled={busy}>
                {translate("Hapus…")}
              </Button>
            }
          >
            {translate("Akun dan tokennya dihapus. Nilai yang dihapus tidak bisa dikembalikan.")}
          </Confirm>
        )}
      </div>
      {choices.length > 1 && (
        <div role="group" aria-label={translate("Pilih akun Instagram")}>
          <p className="m-0">{translate("Login ini menjangkau beberapa akun. Pilih satu:")}</p>
          <div className="actions">
            {choices.map((choice) => (
              <Button
                key={choice.remote_id}
                variant="outline"
                aria-pressed={choice.remote_id === account.remote_id}
                disabled={busy}
                onClick={() => void check(choice.remote_id)}
              >
                @{choice.handle}
              </Button>
            ))}
          </div>
        </div>
      )}
      {error && <Failure error={error} />}
    </article>
  );
}

function NewAccount({ platforms, done }: { platforms: string[]; done: () => void }) {
  const [form, setForm] = useState({ id: "", platform: "", label: "" });
  const selectable = platforms.filter((value) => value !== "tiktok");
  const platform = form.platform || selectable[0] || "";
  const ids = { id: useId(), platform: useId(), label: useId() };
  const { busy, error, run } = useAct(done);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!platform) return;
    void run(async () => {
      await unwrap(
        api.POST("/v1/owner/publishing-accounts", {
          body: { ...form, platform: platform as Account["platform"] },
        }),
      );
      setForm({ id: "", platform: "", label: "" });
    });
  }

  return (
    <details className="mt-3">
      <summary className="font-bold">{translate("Tambah akun")}</summary>
      <form onSubmit={submit} aria-label={translate("Tambah akun")}>
        <div className="fields">
          <div className="field">
            <label htmlFor={ids.id}>{translate("ID akun")}</label>
            <Input
              id={ids.id}
              autoComplete="off"
              spellCheck={false}
              required
              pattern="[a-z][a-z0-9_\-]{0,62}"
              title={translate("Huruf kecil, angka, - dan _")}
              value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor={ids.platform}>{translate("Platform")}</label>
            <NativeSelect
              id={ids.platform}
              value={platform}
              onChange={(e) => setForm({ ...form, platform: e.target.value })}
            >
              {selectable.map((value) => (
                <option key={value} value={value}>
                  {PLATFORMS[value] ?? value}
                </option>
              ))}
            </NativeSelect>
            <span className="muted">
              {translate("TikTok tidak ditambahkan sebagai akun native; gunakan koneksi Zernio di bawah.")}
            </span>
          </div>
          <div className="field">
            <label htmlFor={ids.label}>{translate("Nama tampilan")}</label>
            <Input
              id={ids.label}
              autoComplete="off"
              required
              maxLength={80}
              value={form.label}
              onChange={(e) => setForm({ ...form, label: e.target.value })}
            />
          </div>
        </div>
        <Button type="submit" disabled={busy || !platform}>
          {busy ? translate("Menambahkan…") : translate("Tambah")}
        </Button>
        {error && <Failure error={error} />}
      </form>
    </details>
  );
}

export type ZernioBilling =
  | "unknown"
  | "ok"
  | "payment_required"
  | "owner_verification_required";

export type ZernioErrorInfo = { status?: number; code?: string };

export type ZernioAccountOption = {
  account_id: string;
  username?: string | null;
  display_name?: string | null;
  status?: string | null;
  connection_valid?: boolean;
  send_ready?: boolean;
  sending_active?: boolean;
};

export type ZernioProfileOption = {
  profile_id: string;
  profile_name: string;
  timezone?: string | null;
  accounts?: ZernioAccountOption[];
};

export type ZernioDestinationOption = {
  id: string;
  label: string;
  brand_id: string;
  platform?: string;
};

export type ZernioPanelState = {
  api_key_stored?: boolean;
  checked?: boolean;
  profiles?: ZernioProfileOption[];
  selected_profile_id?: string | null;
  selected_account_id?: string | null;
  connection_valid?: boolean;
  send_ready?: boolean;
  sending_active?: boolean;
  billing?: ZernioBilling;
  restrictions?: string[];
  recovery?: string[];
  error?: ZernioErrorInfo | null;
  binding?: { destination_id: string; profile_id: string; account_id: string } | null;
};

/**
 * Zernio is the only automatic TikTok connection. Every state is read-only: the panel never
 * creates a profile, starts a connection, saves a post, or turns on sending; the Z6.1 flow is
 * linked here as a placeholder and reports no network call.
 */
export function ZernioTikTokPanel({
  state = {},
  destinations = [],
  onCheckConnection,
  onSaveApiKey,
  onStartConnect,
  onBind,
}: {
  state?: ZernioPanelState;
  destinations?: ZernioDestinationOption[];
  onCheckConnection?: () => void;
  onSaveApiKey?: (apiKey: string) => void;
  onStartConnect?: () => void;
  onBind?: (destinationId: string, profileId: string, accountId: string) => void;
}) {
  const ids = { key: useId(), dest: useId() };
  const [apiKey, setApiKey] = useState("");
  const [checkedLocal, setCheckedLocal] = useState(false);
  const [note, setNote] = useState("");
  const [profileId, setProfileId] = useState(state.selected_profile_id ?? "");
  const [accountId, setAccountId] = useState(state.selected_account_id ?? "");
  const [destinationId, setDestinationId] = useState("");
  const [bindChoice, setBindChoice] = useState("");
  const [bindNote, setBindNote] = useState("");

  const profiles = state.profiles ?? [];
  const checked = state.checked ?? checkedLocal;
  const hasError = Boolean(state.error);
  const errorStatus = state.error?.status ?? 0;
  const errorCode = state.error?.code ?? "";
  const denied =
    errorStatus === 401 ||
    errorStatus === 403 ||
    ["unauthorized", "forbidden", "auth_error", "zernio.unauthorized", "zernio.forbidden"].includes(
      errorCode,
    );
  const payment =
    errorStatus === 402 ||
    state.billing === "payment_required" ||
    [
      "payment_required",
      "insufficient_balance",
      "usage_limit_reached",
      "account_deletion_scheduled",
    ].includes(errorCode);
  const rateLimited =
    hasError &&
    (errorStatus === 429 || ["rate_limited", "zernio.rate_limited"].includes(errorCode));
  const unavailable =
    hasError &&
    !denied &&
    !payment &&
    !rateLimited &&
    (errorStatus === 503 ||
      errorStatus === 0 ||
      ["provider_unavailable", "temporarily_unavailable", "timeout"].includes(errorCode));

  const allAccounts = profiles.flatMap((profile) =>
    (profile.accounts ?? []).map((account) => ({
      profile,
      account,
      value: `${profile.profile_id}::${account.account_id}`,
    })),
  );
  const selectedProfile = profiles.find((profile) => profile.profile_id === profileId);
  const selectedAccount = selectedProfile?.accounts?.find(
    (account) => account.account_id === accountId,
  );
  const connectionValid = state.connection_valid ?? selectedAccount?.connection_valid ?? false;
  const sendReady = state.send_ready ?? selectedAccount?.send_ready ?? false;
  const sendingActive = state.sending_active ?? selectedAccount?.sending_active ?? false;
  const connectionState = sendingActive
    ? translate("Pengiriman aktif")
    : sendReady
      ? translate("Siap publikasi")
      : connectionValid
        ? translate("Terhubung")
        : translate("Belum terhubung");
  const tiktokDestinations = destinations.filter(
    (destination) => !destination.platform || destination.platform === "tiktok",
  );
  const restrictions = [...(state.restrictions ?? [])];
  if (connectionValid && !sendReady) {
    restrictions.push(
      translate(
        "Akun terhubung tetapi belum siap kirim: periksa izin publik, batas posting, atau kebutuhan reconnection.",
      ),
    );
  }
  if (!connectionValid && !denied && !payment && profiles.length > 0) {
    restrictions.push(
      translate("Koneksi belum valid: sambungkan ulang akun TikTok di Zernio lalu periksa lagi."),
    );
  }
  const recovery = state.recovery?.length
    ? state.recovery
    : !connectionValid || !sendReady
      ? [translate("Sambungkan ulang akun TikTok di Zernio lalu periksa koneksi lagi.")]
      : [];

  function checkConnection() {
    if (onCheckConnection) {
      onCheckConnection();
      setNote(translate("Pemeriksaan koneksi baca-saja dijalankan."));
      return;
    }
    setCheckedLocal(true);
    setNote(
      translate(
        "Pemeriksaan koneksi baca-saja dihubungkan di Z6.1; tidak ada permintaan jaringan yang dikirim.",
      ),
    );
  }

  function saveKey() {
    if (!apiKey.trim()) return;
    if (onSaveApiKey) onSaveApiKey(apiKey);
    setApiKey("");
    setNote(
      onSaveApiKey
        ? translate("API key dikirim untuk disimpan; nilai tidak ditampilkan kembali.")
        : translate("Penyimpanan API key dihubungkan di Z6.1; tidak ada permintaan jaringan yang dikirim."),
    );
  }

  function bindDestination() {
    if (!destinationId || !bindChoice) return;
    const [chosenProfile, chosenAccount] = bindChoice.split("::");
    if (onBind) onBind(destinationId, chosenProfile, chosenAccount);
    setBindNote(
      onBind
        ? translate("Pemetaan akun terverifikasi dikirim untuk disimpan.")
        : translate("Penyimpanan pemetaan dihubungkan di Z6.1; tidak ada permintaan jaringan yang dikirim."),
    );
  }

  return (
    <section
      className="grid gap-2 rounded-xl bg-muted p-3.5"
      aria-label={translate("Koneksi TikTok (Zernio)")}
    >
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 className="m-0 text-lg font-bold">{translate("Koneksi TikTok (Zernio)")}</h3>
        <span className="badge good">{translate("Penyedia: {provider}", { provider: "Zernio" })}</span>
      </div>
      <p className="muted m-0">
        {translate(
          "Zernio adalah satu-satunya opsi koneksi otomatis TikTok. TikTok native dinonaktifkan sementara.",
        )}
      </p>
      <div className="flex flex-wrap items-center gap-2" role="status">
        <span className={`badge ${connectionValid ? "good" : "warn"}`}>
          {connectionValid ? translate("Koneksi valid") : translate("Koneksi belum valid")}
        </span>
        <span className={`badge ${sendReady ? "good" : "warn"}`}>
          {sendReady ? translate("Siap kirim") : translate("Belum siap kirim")}
        </span>
        <span className={`badge ${sendingActive ? "warn" : "plain"}`}>
          {sendingActive ? translate("Pengiriman aktif") : translate("Pengiriman nonaktif")}
        </span>
        <span className="muted text-sm">
          {translate("Status koneksi: {state}", { state: connectionState })}
        </span>
      </div>
      {denied ? (
        <p className="failure m-0" role="alert">
          {errorStatus === 401
            ? translate("Akses ditolak (401): API key tidak sah. Daftar profil tidak ditampilkan.")
            : errorStatus === 403
              ? translate("Akses ditolak (403): izin tidak cukup. Daftar profil tidak ditampilkan.")
              : translate("Akses ditolak: periksa API key dan izin. Daftar profil tidak ditampilkan.")}{" "}
          {errorCode && <Code>{errorCode}</Code>}
        </p>
      ) : null}
      {payment ? (
        <p className="failure m-0" role="alert">
          {translate(
            "Billing: pembayaran diperlukan (HTTP 402). Periksa dashboard Zernio; tidak ada percobaan ulang otomatis.",
          )}{" "}
          {errorCode && <Code>{errorCode}</Code>}
        </p>
      ) : (
        <p className="muted m-0 text-sm">
          {state.billing === "ok"
            ? translate("Billing: OK")
            : state.billing === "owner_verification_required"
              ? translate(
                  "Billing: jumlah koneksi dan biaya perlu diverifikasi pemilik di dashboard Zernio sebelum menambah koneksi.",
                )
              : translate("Billing: belum diketahui; verifikasi di dashboard Zernio.")}
        </p>
      )}
      {rateLimited ? (
        <p className="failure m-0" role="alert">
          {translate(
            "Batas laju Zernio (429): coba lagi nanti; tidak ada percobaan ulang otomatis dari UI.",
          )}
        </p>
      ) : null}
      {unavailable ? (
        <p className="failure m-0" role="alert">
          {translate("Zernio tidak tersedia sementara ({status}). Coba periksa lagi nanti.", {
            status: errorStatus || "timeout",
          })}
        </p>
      ) : null}
      <div className="field">
        <label htmlFor={ids.key}>{translate("API key Zernio (bertopeng)")}</label>
        <Input
          id={ids.key}
          type="password"
          name="zernio_api_key"
          autoComplete="off"
          spellCheck={false}
          value={apiKey}
          onChange={(event) => setApiKey(event.target.value)}
        />
        <span className="muted">
          {translate("Kunci tidak pernah ditampilkan kembali atau disimpan di browser.")}
        </span>
        <div className="actions">
          <Button type="button" variant="outline" disabled={!apiKey.trim()} onClick={saveKey}>
            {translate("Simpan API key")}
          </Button>
          <span className="muted text-sm" role="status">
            {state.api_key_stored
              ? translate("API key tersimpan (tidak dapat dibaca kembali).")
              : translate("API key belum tersimpan.")}
          </span>
        </div>
      </div>
      <div className="actions">
        <Button type="button" variant="outline" onClick={checkConnection}>
          {translate("Periksa koneksi")}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={!onStartConnect}
          onClick={() => onStartConnect?.()}
        >
          {translate("Sambungkan TikTok (Z6.1)")}
        </Button>
      </div>
      <p className="muted m-0 text-sm">
        {translate(
          "Periksa koneksi hanya membaca profil dan akun Terverifikasi; tidak membuat profil, koneksi, unggahan, atau kiriman.",
        )}
      </p>
      <p className="muted m-0 text-sm" role="note">
        {translate("Alur Sambungkan TikTok dihubungkan di Z6.1; belum ada panggilan jaringan.")}
      </p>
      {note && (
        <p className="muted m-0 text-sm" role="status">
          {note}
        </p>
      )}
      {!denied && checked && !hasError && profiles.length === 0 && (
        <p className="muted m-0">{translate("Belum ada profil Zernio yang terlihat untuk API key ini.")}</p>
      )}
      {!checked && !hasError && profiles.length === 0 && (
        <p className="muted m-0">{translate("Belum terhubung ke Zernio.")}</p>
      )}
      {!denied && profiles.length > 0 && (
        <fieldset className="grid gap-2 rounded-md border p-3">
          <legend className="font-bold">{translate("Profil dan akun terverifikasi")}</legend>
          {profiles.length > 1 && !profileId && (
            <p className="m-0" role="status">
              {translate("Beberapa profil terdeteksi; pilih satu profil.")}
            </p>
          )}
          {profiles.map((profile) => (
            <div key={profile.profile_id} className="grid gap-1">
              <label className="flex min-h-11 items-center gap-2">
                <input
                  type="radio"
                  name="zernio-profile"
                  value={profile.profile_id}
                  checked={profileId === profile.profile_id}
                  onChange={() => {
                    setProfileId(profile.profile_id);
                    setAccountId("");
                  }}
                />
                <span>
                  {profile.profile_name} · <Code>{profile.profile_id}</Code>
                  {profile.timezone && ` · ${profile.timezone}`}
                </span>
              </label>
              {(profile.accounts ?? []).map((account) => (
                <label key={account.account_id} className="flex min-h-11 items-center gap-2 pl-6">
                  <input
                    type="radio"
                    name="zernio-account"
                    value={`${profile.profile_id}::${account.account_id}`}
                    checked={
                      profileId === profile.profile_id && accountId === account.account_id
                    }
                    onChange={() => {
                      setProfileId(profile.profile_id);
                      setAccountId(account.account_id);
                    }}
                  />
                  <span>
                    {account.username ? `@${account.username}` : account.account_id}
                    {account.display_name && ` (${account.display_name})`} · {account.account_id}
                    {account.status && ` · ${account.status}`}
                  </span>
                </label>
              ))}
            </div>
          ))}
          {allAccounts.length > 1 && !selectedAccount && (
            <p className="m-0" role="status">
              {translate("Pilihan ambigu: owner harus memilih akun terverifikasi; tidak ada pilihan bawaan.")}
            </p>
          )}
          {selectedAccount && (
            <p className="muted m-0 break-words text-sm">
              {translate("Identitas akun:")}{" "}
              {selectedAccount.username ? `@${selectedAccount.username}` : selectedAccount.account_id}
              {selectedAccount.display_name && ` (${selectedAccount.display_name})`} ·{" "}
              {translate("profil {name}", { name: selectedProfile?.profile_name ?? "–" })} ·{" "}
              <Code>{selectedAccount.account_id}</Code>
            </p>
          )}
        </fieldset>
      )}
      {(restrictions.length > 0 || recovery.length > 0) && (
        <div className="grid gap-1">
          {restrictions.length > 0 && (
            <div>
              <p className="m-0 font-bold">{translate("Pembatasan")}</p>
              <ul className="m-0">
                {restrictions.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          )}
          {recovery.length > 0 && (
            <div>
              <p className="m-0 font-bold">{translate("Tindakan pemulihan")}</p>
              <ul className="m-0">
                {recovery.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {!denied && tiktokDestinations.length > 0 && (
        <div className="grid gap-2">
          <p className="m-0 font-bold">{translate("Pemetaan ke destinasi brand")}</p>
          {state.binding && (
            <p className="muted m-0 text-sm">
              {translate("Terikat ke {destination}: profil {profile}, akun {account}.", {
                destination: state.binding.destination_id,
                profile: state.binding.profile_id,
                account: state.binding.account_id,
              })}
            </p>
          )}
          <div className="field">
            <label htmlFor={ids.dest}>{translate("Destinasi brand TikTok")}</label>
            <NativeSelect
              id={ids.dest}
              value={destinationId}
              onChange={(event) => setDestinationId(event.target.value)}
            >
              <option value="">{translate("Pilih destinasi brand…")}</option>
              {tiktokDestinations.map((destination) => (
                <option key={destination.id} value={destination.id}>
                  {destination.label} ({destination.brand_id})
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="field">
            <label htmlFor={`${ids.dest}-account`}>{translate("Akun terverifikasi untuk destinasi")}</label>
            <NativeSelect
              id={`${ids.dest}-account`}
              value={bindChoice}
              onChange={(event) => setBindChoice(event.target.value)}
            >
              <option value="">{translate("Pilih akun terverifikasi…")}</option>
              {allAccounts.map(({ profile, account, value }) => (
                <option key={value} value={value}>
                  {account.username ? `@${account.username}` : account.account_id} ·{" "}
                  {profile.profile_name}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="actions">
            <Button
              type="button"
              variant="outline"
              disabled={!destinationId || !bindChoice}
              onClick={bindDestination}
            >
              {translate("Simpan pemetaan")}
            </Button>
            <span className="muted text-sm" role="status">
              {bindNote}
            </span>
          </div>
          <p className="muted m-0 text-sm">
            {translate("Pemetaan tidak mengubah binding lama saat pemeriksaan gagal atau pilihan ambigu.")}
          </p>
        </div>
      )}
      <p className="muted m-0 text-sm">
        {translate("UI ini tidak menyalakan pengiriman dan tidak membuat post.")}
      </p>
    </section>
  );
}

export function PublishingAccounts() {
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/publishing-accounts")), []), false);
  const options = useResource(useCallback(() => unwrap(api.GET("/v1/owner/production-options")), []), false);
  const destinations = useResource(useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []), false);
  return (
    <SectionCard
      icon="link"
      title={translate("Akun publikasi bersama")}
      note={translate("Satu login Instagram atau TikTok bisa dipakai beberapa brand.")}
    >
      <Loaded resource={list} what={translate("akun publikasi")}>
        {(items) => (
          <>
            {items.length === 0 ? (
              <p className="empty">{translate("Belum ada akun.")}</p>
            ) : (
              <div className="grid gap-2.5">
                {items.map((account) => (
                  <AccountCard key={account.id} account={account} reload={list.reload} />
                ))}
              </div>
            )}
            <NewAccount platforms={options.data?.account_platforms ?? []} done={list.reload} />
          </>
        )}
      </Loaded>
      <ZernioConnect destinations={destinations.data ?? []} />
    </SectionCard>
  );
}
