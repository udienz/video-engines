/** Owner flow to connect TikTok through Zernio from Studio settings. */
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { when } from "../format";
import { translate } from "../i18n";
import {
  ZernioApiError,
  checkZernioProfiles,
  createZernioProfile,
  deleteZernioCredential,
  getZernioCredential,
  getZernioOAuthStatus,
  getZernioStatus,
  putZernioCredential,
  recheckZernioOAuth,
  saveZernioBinding,
  startZernioConnect,
  type ZernioCheck,
  type ZernioCredentialState,
  type ZernioOAuthResult,
  type ZernioStatus,
} from "./zernioApi";
import { tiktokReadiness } from "./zernioReadiness";

export type ConnectDestination = {
  id: string;
  label: string;
  brand_id: string;
  platform?: string;
  enabled?: boolean;
};

export const ZERNIO_RETURN_HASH = "ve.zernio.returnHash";

/** Where the connect flow lives on the Publikasi tab, and the events that keep cards in sync. */
export const ZERNIO_CONNECT_SECTION_ID = "zernio-section";
export const ZERNIO_SELECT_DESTINATION = "ve.zernio.select-destination";
/** The detail names the destination; without one the key changed, which concerns every card. */
export const ZERNIO_CHANGED = "ve.zernio.changed";

type FailureInfo = { code?: string; title: string; detail: string };
type Action = { kind: string; seq: number; destinationId: string; profileId?: string; accountId?: string };

function failureOf(caught: unknown): FailureInfo {
  if (caught instanceof ZernioApiError) {
    const code = caught.code;
    if (caught.status === 401 || code === "unauthorized" || code === "zernio.unauthorized") {
      return {
        code,
        title: translate("Akses ditolak (401): API key atau sesi tidak sah."),
        detail: translate("Periksa API key Zernio atau masuk ulang; daftar profil tidak ditampilkan."),
      };
    }
    if (caught.status === 403 || code === "forbidden" || code === "zernio.forbidden") {
      return {
        code,
        title: translate("Akses ditolak (403): izin tidak cukup."),
        detail: translate("API key tidak diizinkan untuk tindakan ini; periksa izin di dashboard Zernio."),
      };
    }
    if (
      caught.status === 402 ||
      ["zernio.payment_required", "payment_required", "insufficient_balance", "usage_limit_reached"].includes(
        code,
      )
    ) {
      return {
        code,
        title: translate("Billing: pembayaran diperlukan (HTTP 402)."),
        detail: translate("Periksa dashboard Zernio; tidak ada percobaan ulang otomatis."),
      };
    }
    if (code === "zernio.binding_already_used") {
      return {
        code,
        title: translate("Konflik binding (zernio.binding_already_used): akun Zernio ini sudah dipakai destinasi atau brand lain."),
        detail: translate("Pilih akun lain atau periksa binding destinasi yang sudah ada."),
      };
    }
    if (caught.status === 429 || code === "zernio.rate_limited" || code === "rate_limited") {
      return {
        code,
        title: translate("Batas laju Zernio (429)."),
        detail: translate("Coba lagi nanti; tidak ada percobaan ulang otomatis dari UI."),
      };
    }
    return {
      code,
      title: translate("Permintaan gagal (HTTP {status}).", { status: caught.status }),
      detail: caught.message,
    };
  }
  return {
    title: translate("Permintaan gagal."),
    detail: caught instanceof Error ? caught.message : String(caught),
  };
}

const PENDING_OAUTH = new Set([
  "awaiting_authorization",
  "creating",
  "pending",
  "uncertain",
  "awaiting_selection",
]);

const FAILED_OAUTH = new Set(["blocked", "expired", "failed", "oauth_denied"]);

function defaultNavigate(url: string) {
  window.location.assign(url);
}

export function ZernioConnect({
  destinations,
  onNavigate,
  onChanged,
}: {
  destinations: ConnectDestination[];
  onNavigate?: (url: string) => void;
  onChanged?: () => void;
}) {
  const ids = { key: useId(), dest: useId(), profile: useId() };
  const tiktokDestinations = destinations.filter(
    (destination) => !destination.platform || destination.platform === "tiktok",
  );
  const [selectedId, setDestinationId] = useState(() => {
    try {
      return window.sessionStorage.getItem("ve.zernio.destination") ?? "";
    } catch {
      return "";
    }
  });
  const destinationId = tiktokDestinations.some((item) => item.id === selectedId)
    ? selectedId
    : (tiktokDestinations[0]?.id ?? "");
  const destinationRef = useRef(destinationId);

  const mounted = useRef(true);
  const actionRef = useRef<Action | null>(null);
  const seqRef = useRef(0);
  const creatingRef = useRef(false);
  const requestedRef = useRef<string | null>(null);

  const [credential, setCredential] = useState<{
    loading: boolean;
    configured: boolean;
    updated_at?: string | null;
  }>({ loading: true, configured: false });
  const [statusData, setStatusData] = useState<ZernioStatus | null>(null);
  const [oauth, setOauth] = useState<ZernioOAuthResult | null>(null);
  const [checkData, setCheckData] = useState<ZernioCheck | null>(null);
  const [checkFailed, setCheckFailed] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [profileName, setProfileName] = useState("");
  const [busy, setBusy] = useState<Action | null>(null);
  const [creatingProfile, setCreatingProfile] = useState(false);
  const [failure, setFailure] = useState<FailureInfo | null>(null);
  const [notice, setNotice] = useState("");
  const [bindingNotice, setBindingNotice] = useState("");

  function destinationLabel(id: string): string {
    return destinations.find((item) => item.id === id)?.label ?? id;
  }
  function destinationBrand(id: string): string {
    return destinations.find((item) => item.id === id)?.brand_id ?? "–";
  }
  function finish(action: Action) {
    if (actionRef.current === action) {
      actionRef.current = null;
      if (mounted.current) setBusy(null);
      openRequested();
    }
  }
  /** Moves to the destination a card asked for, now or as soon as the running action is done. */
  function openRequested() {
    const wanted = requestedRef.current;
    if (!wanted || actionRef.current || creatingRef.current || !mounted.current) return;
    requestedRef.current = null;
    changeDestination(wanted);
  }
  function announce(changedDestination: string | null) {
    window.dispatchEvent(new CustomEvent(ZERNIO_CHANGED, { detail: changedDestination }));
    onChanged?.();
  }
  function begin(kind: string, extra?: { profileId?: string; accountId?: string }): Action | null {
    if (actionRef.current || creatingRef.current) return null;
    const action: Action = { kind, seq: ++seqRef.current, destinationId, ...extra };
    actionRef.current = action;
    setBusy(action);
    setFailure(null);
    setNotice("");
    setBindingNotice("");
    return action;
  }
  function isCurrent(action: Action): boolean {
    return (
      mounted.current &&
      actionRef.current === action &&
      destinationRef.current === action.destinationId &&
      action.seq === seqRef.current
    );
  }

  const [previousDestination, setPreviousDestination] = useState(destinationId);
  if (previousDestination !== destinationId) {
    setPreviousDestination(destinationId);
    setCheckData(null);
    setCheckFailed(false);
    setOauth(null);
    setFailure(null);
    setBindingNotice("");
    setNotice("");
  }

  useEffect(() => {
    destinationRef.current = destinationId;
    if (!destinationId) return;
    let alive = true;
    const seq = seqRef.current;
    getZernioOAuthStatus(destinationId).then(
      (result) => {
        if (alive && seq === seqRef.current && result?.destination_id === destinationId) {
          setOauth(result);
        }
      },
      (caught) => {
        if (alive && seq === seqRef.current) setFailure(failureOf(caught));
      },
    );
    return () => { alive = false; };
  }, [destinationId]);

  const openRequestedRef = useRef(openRequested);
  useEffect(() => {
    openRequestedRef.current = openRequested;
  });

  // A TikTok destination card asks this section to take over its destination before scrolling here.
  useEffect(() => {
    const select = (event: Event) => {
      requestedRef.current = (event as CustomEvent<string>).detail;
      openRequestedRef.current();
    };
    window.addEventListener(ZERNIO_SELECT_DESTINATION, select);
    return () => window.removeEventListener(ZERNIO_SELECT_DESTINATION, select);
  }, []);

  useEffect(() => {
    mounted.current = true;
    try {
      window.sessionStorage.removeItem("ve.zernio.destination");
      const saved = window.sessionStorage.getItem(ZERNIO_RETURN_HASH);
      if (saved && /^#\//.test(saved)) {
        if (!window.location.hash || window.location.hash === "#/" || window.location.hash === "#") {
          window.location.hash = saved;
        }
        window.sessionStorage.removeItem(ZERNIO_RETURN_HASH);
      }
    } catch {
      // Storage can be disabled; the clean route still loads.
    }
    let alive = true;
    getZernioCredential().then(
      (state: ZernioCredentialState) => {
        if (alive) {
          setCredential({
            loading: false,
            configured: Boolean(state.configured),
            updated_at: state.updated_at ?? null,
          });
        }
      },
      (caught) => {
        if (alive) {
          setCredential({ loading: false, configured: false });
          setFailure(failureOf(caught));
        }
      },
    );
    getZernioStatus().then(
      (state) => {
        if (alive) setStatusData(state);
      },
      () => undefined,
    );
    return () => {
      alive = false;
      mounted.current = false;
    };
  }, []);

  function changeDestination(value: string) {
    if (actionRef.current || creatingRef.current) return;
    seqRef.current += 1;
    destinationRef.current = value;
    setDestinationId(value);
  }

  async function refreshConnection(action: Action) {
    const [statusResult, checkResult] = await Promise.allSettled([
      getZernioStatus(action.destinationId),
      checkZernioProfiles(action.destinationId),
    ]);
    if (!isCurrent(action)) return;
    if (statusResult.status === "fulfilled") setStatusData(statusResult.value);
    setCheckFailed(checkResult.status === "rejected");
    if (checkResult.status === "fulfilled") setCheckData(checkResult.value);
    else {
      setCheckData(null);
      setFailure(failureOf(checkResult.reason));
    }
  }

  async function applyOAuthResult(action: Action, result: ZernioOAuthResult) {
    setOauth(result);
    const state = result.status ?? "";
    if (state === "connected") {
      setNotice(translate("TikTok terhubung lewat Zernio; status koneksi diperbarui."));
      await refreshConnection(action);
    } else if (state === "awaiting_selection") {
      setNotice(
        translate("Zernio meminta pemilihan akun eksplisit; selesaikan di Zernio lalu tekan Periksa lagi."),
      );
    } else if (PENDING_OAUTH.has(state)) {
      setNotice(
        translate("Otorisasi TikTok belum selesai; tekan Periksa lagi setelah login di Zernio."),
      );
    }
  }

  async function saveKey(event: FormEvent) {
    event.preventDefault();
    const value = apiKey.trim();
    if (!value) return;
    const action = begin("credential");
    if (!action) return;
    try {
      await putZernioCredential(value);
      if (!isCurrent(action)) return;
      setApiKey("");
      setCheckData(null);
      setCheckFailed(false);
      setOauth(null);
      setStatusData(null);
      announce(null);
      setNotice(translate("API key dikirim untuk disimpan; nilai tidak ditampilkan kembali."));
      let next: ZernioCredentialState = { configured: true, updated_at: null };
      try {
        next = await getZernioCredential();
      } catch {
        next = { configured: true, updated_at: null };
      }
      if (isCurrent(action)) {
        setCredential({
          loading: false,
          configured: Boolean(next.configured),
          updated_at: next.updated_at ?? null,
        });
      }
    } catch (caught) {
      if (isCurrent(action)) setFailure(failureOf(caught));
    } finally {
      finish(action);
    }
  }

  async function removeKey() {
    const action = begin("credential");
    if (!action) return;
    try {
      await deleteZernioCredential();
      if (!isCurrent(action)) return;
      setApiKey("");
      setCredential({ loading: false, configured: false, updated_at: null });
      setStatusData(null);
      setCheckData(null);
      setCheckFailed(false);
      setOauth(null);
      setNotice(translate("API key Zernio dihapus."));
      announce(null);
    } catch (caught) {
      if (isCurrent(action)) setFailure(failureOf(caught));
    } finally {
      finish(action);
    }
  }

  async function checkConnection() {
    const action = begin("check");
    if (!action) return;
    try {
      setCheckData(null);
      setCheckFailed(false);
      const data = await checkZernioProfiles(action.destinationId);
      if (!isCurrent(action)) return;
      setCheckData(data);
      setNotice(translate("Pemeriksaan koneksi selesai; tidak ada perubahan yang dibuat."));
    } catch (caught) {
      if (isCurrent(action)) {
        setCheckFailed(true);
        setFailure(failureOf(caught));
      }
    } finally {
      finish(action);
    }
  }

  async function startConnect(kind: "connect" | "reconnect", profileId?: string) {
    const action = begin(kind);
    if (!action) return;
    try {
      const result = await startZernioConnect(action.destinationId, kind, profileId);
      if (!isCurrent(action)) return;
      if (result.status === "connected") {
        await applyOAuthResult(action, result);
        return;
      }
      if (result.auth_url) {
        if (!/^https:\/\//.test(result.auth_url)) {
          setFailure({
            code: "zernio.oauth.invalid_auth_url",
            title: translate("URL otorisasi Zernio tidak valid."),
            detail: translate("Hanya URL HTTPS yang diterima; periksa dashboard Zernio."),
          });
          return;
        }
        try {
          window.sessionStorage.setItem("ve.zernio.destination", action.destinationId);
          if (window.location.hash) {
            window.sessionStorage.setItem(ZERNIO_RETURN_HASH, window.location.hash);
          }
        } catch {
          // Storage is optional; only the route hint is skipped.
        }
        setOauth(result);
        setNotice(
          translate(
            "Lanjutkan otorisasi TikTok di Zernio; setelah selesai Studio kembali ke halaman ini dan memeriksa status.",
          ),
        );
        (onNavigate ?? defaultNavigate)(result.auth_url);
        return;
      }
      await applyOAuthResult(action, result);
    } catch (caught) {
      if (isCurrent(action)) setFailure(failureOf(caught));
    } finally {
      finish(action);
    }
  }

  async function recheckOAuth() {
    const action = begin("recheck");
    if (!action) return;
    try {
      const result = await recheckZernioOAuth(action.destinationId);
      if (!isCurrent(action)) return;
      await applyOAuthResult(action, result);
    } catch (caught) {
      if (isCurrent(action)) setFailure(failureOf(caught));
    } finally {
      finish(action);
    }
  }

  async function bindAccount(profileId: string, accountId: string) {
    const account = (checkData?.accounts ?? []).find(
      (item) => item.id === accountId && item.profile_id === profileId,
    );
    const label = account?.username ? `@${account.username}` : accountId;
    const targetLabel = destinationLabel(destinationId);
    const action = begin("binding", { profileId, accountId });
    if (!action) return;
    try {
      await saveZernioBinding(action.destinationId, profileId, accountId);
      if (!isCurrent(action)) return;
      setOauth(null);
      setBindingNotice(
        translate("Akun terverifikasi {account} diikat ke destinasi {destination}.", {
          account: label,
          destination: targetLabel,
        }),
      );
      announce(action.destinationId);
      await refreshConnection(action);
    } catch (caught) {
      if (isCurrent(action)) setFailure(failureOf(caught));
    } finally {
      finish(action);
    }
  }

  async function addProfile() {
    if (creatingRef.current || actionRef.current) return;
    const name = profileName.trim() || "Studio";
    const target = destinationId;
    creatingRef.current = true;
    setCreatingProfile(true);
    setFailure(null);
    setNotice("");
    setBindingNotice("");
    const seq = ++seqRef.current;
    try {
      const made = await createZernioProfile(name);
      if (!mounted.current || seq !== seqRef.current || destinationRef.current !== target) return;
      setProfileName("");
      setNotice(translate("Profil Zernio {name} dibuat.", { name: made.name ?? name }));
      const [statusResult, checkResult] = await Promise.allSettled([
        getZernioStatus(target),
        checkZernioProfiles(target),
      ]);
      if (!mounted.current || seq !== seqRef.current || destinationRef.current !== target) return;
      if (statusResult.status === "fulfilled") setStatusData(statusResult.value);
      setCheckFailed(checkResult.status === "rejected");
      setCheckData(checkResult.status === "fulfilled" ? checkResult.value : null);
    } catch (caught) {
      if (mounted.current) setFailure(failureOf(caught));
    } finally {
      creatingRef.current = false;
      if (mounted.current) setCreatingProfile(false);
      openRequested();
    }
  }

  const statusBinding = statusData?.bindings?.find((item) => item.destination_id === destinationId) ?? null;
  const selectedBinding = checkData ? (checkData.binding ?? null) : statusBinding;
  const selectedAccount =
    (checkData?.accounts ?? []).find(
      (account) =>
        account.id === selectedBinding?.account_id &&
        account.profile_id === selectedBinding?.profile_id,
    ) ?? null;
  const bindingValid = Boolean(checkData?.binding_valid && selectedBinding);
  const connected = bindingValid && Boolean(checkData?.connection_valid);
  const readiness = tiktokReadiness({
    enabled: tiktokDestinations.find((item) => item.id === destinationId)?.enabled ?? true,
    keyConfigured: credential.loading || credential.configured,
    bound: selectedBinding !== null || (statusData === null && !checkData),
    check: checkData,
    failed: checkFailed,
    checking: busy?.kind === "check",
  });
  const needsReconnect = Boolean(checkData && selectedBinding) && (!bindingValid || Boolean(selectedAccount?.needs_reconnection));
  const usableAccounts = (checkData?.accounts ?? []).filter(
    (account) => account.connection_valid && !account.needs_reconnection,
  );
  const showConnect = Boolean(destinationId) && !selectedBinding && usableAccounts.length === 0 && (!checkData || Boolean(checkData.profiles?.length));
  const showReconnect = Boolean(selectedBinding) && needsReconnect;
  const hasProfiles = (checkData?.profiles ?? []).length > 0;
  const hasAccounts = (checkData?.accounts ?? []).length > 0;
  const oauthState = oauth?.status ?? "";
  const oauthPending = PENDING_OAUTH.has(oauthState);
  const oauthFailed = FAILED_OAUTH.has(oauthState);
  const oauthBilling =
    oauthFailed &&
    (oauth?.http_status === 402 || /payment_required/.test(oauth?.code ?? ""));

  return (
    <section
      className="grid gap-2 rounded-xl bg-muted p-3.5"
      aria-label={translate("Koneksi TikTok (Zernio)")}
      id={ZERNIO_CONNECT_SECTION_ID}
      tabIndex={-1}
    >
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 className="m-0 text-lg font-bold">{translate("Koneksi TikTok (Zernio)")}</h3>
        <span className="badge good">
          {translate("Penyedia: {provider}", { provider: "Zernio" })}
        </span>
      </div>
      <p className="muted m-0">
        {translate(
          "Video dikirim ke TikTok lewat Zernio.",
        )}
      </p>
      <div className="flex flex-wrap items-center gap-2" role="status" aria-live="polite">
        <span className={`badge ${connected ? "good" : "warn"}`}>
          {checkFailed
            ? translate("Pemeriksaan gagal")
            : !checkData && credential.configured
            ? translate("Koneksi belum diperiksa")
            : connected ? translate("Terhubung") : translate("Belum terhubung")}
        </span>
        <span className={`badge ${readiness.ready ? "good" : "warn"}`}>{readiness.label}</span>
      </div>
      {readiness.reason && <p className="text-warn m-0">{readiness.reason}</p>}
      <p className="muted m-0 text-sm">
        {translate(
          "Siap publikasi berarti tujuan aktif, akun terhubung, dan TikTok sedang menerima posting dari akun ini.",
        )}
      </p>
      {!connected && (!credential.configured || Boolean(checkData)) && (
        <p className="muted m-0">{translate("Belum terhubung ke Zernio.")}</p>
      )}
      {failure && (
        <p className="failure m-0" role="alert">
          <strong>{failure.title}</strong> {failure.detail}{" "}
          {failure.code && <code>{failure.code}</code>}
        </p>
      )}
      {notice && (
        <p className="muted m-0 text-sm" role="status">
          {notice}
        </p>
      )}
      {bindingNotice && (
        <p className="muted m-0 text-sm" role="status">
          {bindingNotice}
        </p>
      )}
      {oauth && oauthState && oauthState !== "none" && (
        <div className="grid gap-1" role={oauthFailed ? "alert" : "status"}>
          {oauthBilling ? (
            <p className="failure m-0">
              {translate(
                "Billing: pembayaran diperlukan (HTTP 402). Periksa dashboard Zernio; tidak ada percobaan ulang otomatis.",
              )}
            </p>
          ) : oauth?.code === "zernio.oauth.oauth_denied" || oauthState === "oauth_denied" ? (
            <p className="failure m-0">
              {translate("Otorisasi TikTok dibatalkan. Periksa koneksi untuk mencoba lagi.")}
            </p>
          ) : oauthState === "connected" && !selectedBinding ? (
            <p className="m-0">
              {translate("Periksa koneksi lalu pilih Gunakan akun ini untuk menyimpan akun TikTok pada destinasi ini.")}
            </p>
          ) : oauthState === "connected" && !checkData ? (
            <p className="m-0">
              {translate("TikTok terhubung lewat Zernio.")}{" "}
              {oauth.connection_valid ? translate("Koneksi valid.") : translate("Koneksi belum valid.")}
            </p>
          ) : oauthState === "connected" ? null : oauthState === "awaiting_selection" ? (
            <p className="m-0">
              {translate(
                "Zernio meminta pemilihan akun eksplisit (awaiting_selection). Pilih akun di Zernio lalu tekan Periksa lagi.",
              )}
            </p>
          ) : oauthFailed ? (
            <p className="failure m-0">
              {oauth.code === "zernio.oauth.expired" || oauthState === "expired"
                ? translate("Otorisasi TikTok kedaluwarsa.")
                : translate("Otorisasi TikTok tidak selesai.")}{" "}
              {oauth.code && <code>{oauth.code}</code>}{" "}
              {translate("Periksa izin di Zernio lalu mulai ulang koneksi.")}
            </p>
          ) : (
            <p className="muted m-0">
              {translate("Otorisasi TikTok tertunda ({status}).", { status: oauthState })}
            </p>
          )}
          {oauthPending && (
            <div className="actions">
              <Button
                type="button"
                variant="outline"
                disabled={busy !== null}
                onClick={() => void recheckOAuth()}
              >
                {translate("Periksa lagi")}
              </Button>
              <span className="muted text-sm">
                {translate("Periksa lagi meminta status terbaru dari Zernio tanpa membuat koneksi baru.")}
              </span>
            </div>
          )}
        </div>
      )}
      {tiktokDestinations.length > 0 ? (
        <div className="field">
          <label htmlFor={ids.dest}>{translate("Destinasi brand TikTok")}</label>
          <NativeSelect
            id={ids.dest}
            value={destinationId}
            disabled={busy !== null || creatingProfile}
            onChange={(event) => changeDestination(event.target.value)}
          >
            {tiktokDestinations.map((destination) => (
              <option key={destination.id} value={destination.id}>
                {destination.label} ({destination.brand_id})
              </option>
            ))}
          </NativeSelect>
          <span className="muted">
            {translate("Pilih destinasi brand; binding dan koneksi disimpan per destinasi.")}
          </span>
        </div>
      ) : (
        <p className="muted m-0">{translate("Belum ada destinasi TikTok.")}</p>
      )}
      <fieldset className="grid gap-2 rounded-md border p-3">
        <legend className="font-bold">{translate("API key Zernio")}</legend>
        {credential.loading ? (
          <p className="muted m-0" role="status">
            {translate("Memuat status API key…")}
          </p>
        ) : credential.configured ? (
          <p className="m-0" role="status">
            {translate("API key tersimpan (tidak dapat dibaca kembali).")}
            {credential.updated_at && ` ${translate("Diperbarui {time}.", { time: when(credential.updated_at) })}`}
          </p>
        ) : (
          <>
            <p className="m-0" role="status">
              {translate("API key belum tersimpan.")}
            </p>
            <p className="m-0 text-sm">
              <a
                href="https://zernio.com/dashboard/api-keys"
                target="_blank"
                rel="noopener noreferrer"
              >
                {translate("Buka API keys Zernio")}
              </a>{" "}
              {translate("untuk membuat atau menyalin API key.")}
            </p>
          </>
        )}
        <form className="grid gap-2" onSubmit={(event) => void saveKey(event)}>
          <label htmlFor={ids.key}>{translate("API key Zernio (hanya tulis)")}</label>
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
            <Button type="submit" variant="outline" disabled={!apiKey.trim() || busy !== null}>
              {translate("Simpan API key")}
            </Button>
            {credential.configured && (
              <Button
                type="button"
                variant="outline"
                disabled={busy !== null}
                onClick={() => void removeKey()}
              >
                {translate("Hapus API key")}
              </Button>
            )}
          </div>
        </form>
      </fieldset>
      <div className="actions">
        <Button
          type="button"
          variant="outline"
          disabled={!credential.configured || busy !== null}
          onClick={() => void checkConnection()}
        >
          {translate("Periksa koneksi")}
        </Button>
        <span className="muted text-sm">
          {translate(
            "Periksa koneksi hanya membaca profil dan akun terverifikasi; tidak membuat profil, koneksi, unggahan, atau kiriman.",
          )}
        </span>
      </div>
      {checkData && (
        <div className="grid gap-2">
          {(checkData.connection_cost?.payment_required ||
            checkData.problems?.includes("zernio.payment_required")) && (
            <p className="failure m-0" role="alert">
              {translate(
                "Billing: pembayaran diperlukan (HTTP 402). Periksa dashboard Zernio; tidak ada percobaan ulang otomatis.",
              )}
            </p>
          )}
          <p className="muted m-0 text-sm">
            {translate(
              "Biaya koneksi belum terverifikasi; periksa jumlah koneksi, paket, dan billing di dashboard Zernio sebelum menambah koneksi.",
            )}
          </p>
          {(checkData.problems ?? []).length > 0 && (
            <p className="muted m-0 text-sm">
              {translate("Temuan pemeriksaan:")}{" "}
              {(checkData.problems ?? []).map((problem, index) => (
                <span key={problem}>
                  {index > 0 && " · "}
                  <code>{problem}</code>
                </span>
              ))}
            </p>
          )}
          {checkData.selection_required && (
            <p className="m-0" role="status">
              {translate(
                "Pilihan akun ambigu: pilih satu akun terverifikasi secara eksplisit; tidak ada pilihan bawaan.",
              )}
            </p>
          )}
          {selectedBinding && checkData && (
            <p className="m-0 text-sm" role="status">
              {translate("Binding destinasi ini: profil {profile}, akun {account}, koneksi {connection}.", {
                profile: selectedBinding.profile_id,
                account: selectedBinding.account_id,
                connection: selectedBinding.connection_id ?? translate("belum ada"),
              })}{" "}
              {checkData.binding_valid ? translate("Binding valid.") : translate("Binding perlu diperbarui.")}
              {(checkData.binding_problems ?? []).length > 0 &&
                ` · ${(checkData.binding_problems ?? []).join(" · ")}`}
            </p>
          )}
          {(checkData.profiles ?? []).map((profile) => {
            const accounts = (checkData.accounts ?? []).filter(
              (account) => account.profile_id === profile.id,
            );
            return (
              <div key={profile.id} className="grid gap-1 rounded-md border p-2">
                <p className="m-0 font-bold">
                  {profile.name} · <code>{profile.id}</code>
                  {profile.timezone ? ` · ${profile.timezone}` : ""}
                </p>
                {accounts.length === 0 && (
                  <p className="muted m-0 text-sm">
                    {translate("Belum ada akun TikTok terverifikasi di profil ini.")}
                  </p>
                )}
                {accounts.map((account) => (
                  <div
                    key={account.id}
                    role="group"
                    aria-label={translate("Akun TikTok @{username}", {
                      username: account.username ?? account.id,
                    })}
                    className="grid gap-1"
                  >
                    <p className="m-0 text-sm">
                      @{account.username ?? account.id}
                      {account.display_name ? ` (${account.display_name})` : ""} ·{" "}
                      <code>{account.id}</code>
                      {account.status ? ` · ${account.status}` : ""}
                    </p>
                    <p className="muted m-0 text-sm">
                      {account.connection_valid
                        ? translate("Koneksi valid")
                        : translate("Koneksi belum valid")}{" "}
                      · {account.send_ready ? translate("Siap publikasi") : translate("Belum siap publikasi")}
                      {account.needs_reconnection && ` · ${translate("Perlu sambungkan ulang")}`}
                      {(account.problems ?? []).length > 0 &&
                        ` · ${(account.problems ?? []).join(" · ")}`}
                    </p>
                    <div className="actions">
                      <Button
                        type="button"
                        variant="outline"
                        disabled={busy !== null || !destinationId || !account.connection_valid || account.needs_reconnection}
                        onClick={() => void bindAccount(profile.id, account.id)}
                      >
                        {translate("Gunakan akun ini")}
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            );
          })}
          {hasProfiles && !hasAccounts && (
            <p className="muted m-0 text-sm">
              {translate("Profil ada, tetapi belum ada akun TikTok terverifikasi.")}
            </p>
          )}
        </div>
      )}
      {(statusData?.bindings ?? []).length > 0 && (
        <div className="grid gap-1">
          <p className="m-0 font-bold">{translate("Binding Zernio tersimpan")}</p>
          <ul className="m-0">
            {(statusData?.bindings ?? []).map((binding) => (
              <li key={binding.destination_id}>
                {translate(
                  "Destinasi {destination} (brand {brand}) memakai profil {profile} dan akun {account}.",
                  {
                    destination: destinationLabel(binding.destination_id),
                    brand: binding.brand_id ?? "–",
                    profile: binding.profile_id,
                    account: binding.account_id,
                  },
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {!bindingValid && showReconnect && (
        <fieldset className="grid gap-2 rounded-md border p-3">
          <legend className="font-bold">{translate("Profil tujuan TikTok")}</legend>
          <p className="m-0 text-sm">
            {translate("Destinasi: {label} · brand {brand} · ID {id}", {
              label: destinationLabel(destinationId),
              brand: destinationBrand(destinationId),
              id: destinationId || "–",
            })}
          </p>
          <p className="m-0 text-sm">
            {translate("Binding destinasi ini perlu diperbarui sebelum dapat dipakai.")}
          </p>
          <div className="actions">
            <Button
              type="button"
              variant="outline"
              disabled={!credential.configured || busy !== null || oauthPending}
              onClick={() => void startConnect("reconnect")}
            >
              {translate("Sambungkan ulang")}
            </Button>
            <span className="muted text-sm">
              {translate(
                "Sambungkan ulang memakai akun dari binding destinasi ini; backend menentukan reconnectAccountId.",
              )}
            </span>
          </div>
        </fieldset>
      )}
      {!bindingValid && showConnect && (
        <fieldset className="grid gap-2 rounded-md border p-3">
          <legend className="font-bold">{translate("Profil tujuan TikTok")}</legend>
          <p className="m-0 text-sm">
            {translate("Destinasi: {label} · brand {brand} · ID {id}", {
              label: destinationLabel(destinationId),
              brand: destinationBrand(destinationId),
              id: destinationId || "–",
            })}
          </p>
          <div>
            <p className="m-0 font-bold">{translate("Izin yang diminta:")}</p>
            <ul className="m-0 text-sm">
              <li>{translate("Membaca profil dan akun TikTok di Zernio")}</li>
              <li>{translate("Menyiapkan koneksi atau binding TikTok untuk destinasi brand ini")}</li>
              <li>{translate("Tidak membuat post atau unggahan")}</li>
            </ul>
          </div>
          <div className="actions">
            {(checkData?.profiles ?? []).map((profile) => (
              <div key={profile.id} role="group" aria-label={profile.name} className="grid gap-1">
                <span>{profile.name} · <code>{profile.id}</code></span>
                <Button
                  type="button"
                  variant="outline"
                  disabled={!credential.configured || busy !== null || oauthPending}
                  onClick={() => void startConnect("connect", profile.id)}
                >
                  {translate("Sambungkan TikTok")}
                </Button>
              </div>
            ))}
            {!checkData && (
              <>
                <Button type="button" variant="outline" disabled>
                  {translate("Sambungkan TikTok")}
                </Button>
                {credential.configured && (
                  <span className="muted text-sm">
                    {translate("Tekan Periksa koneksi untuk memilih profil atau akun TikTok.")}
                  </span>
                )}
              </>
            )}
            {!credential.configured && (
              <span className="muted text-sm">
                {translate("Simpan API key Zernio dulu untuk menyambungkan TikTok.")}
              </span>
            )}
          </div>
        </fieldset>
      )}
      {credential.configured && checkData && !hasProfiles && !bindingValid && (
        <fieldset className="grid gap-2 rounded-md border p-3">
          <legend className="font-bold">{translate("Profil Zernio terpisah")}</legend>
          <p className="muted m-0 text-sm">
            {translate(
              "Buat profil Zernio baru hanya bila workspace belum punya profil yang cocok. Satu klik mengirim satu permintaan; backend idempoten.",
            )}
          </p>
          <label htmlFor={ids.profile}>{translate("Nama profil Zernio baru")}</label>
          <Input
            id={ids.profile}
            name="zernio_profile_name"
            autoComplete="off"
            maxLength={80}
            placeholder="Studio"
            value={profileName}
            onChange={(event) => setProfileName(event.target.value)}
          />
          <div className="actions">
            <Button
              type="button"
              variant="outline"
              disabled={creatingProfile || busy !== null}
              onClick={() => void addProfile()}
            >
              {translate("Buat profil terpisah")}
            </Button>
          </div>
        </fieldset>
      )}
      <p className="muted m-0 text-sm">
        {translate("UI ini tidak membuat post.")}
      </p>
    </section>
  );
}
