import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, ApiError, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { useT } from "../i18n";
import { Failure } from "../parts";
import { SectionCard } from "./SectionCard";

/** Which sign-in methods this deployment accepts, and the switch the owner may flip. */
export function Security() {
  const t = useT();
  const auth = useResource(useCallback(() => unwrap(api.GET("/v1/owner/auth")), []), false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | undefined>();
  const [note, setNote] = useState<string | undefined>();

  async function change(enabled: boolean) {
    if (!enabled && !window.confirm(t("Matikan masuk dengan password? Semua sesi password langsung berakhir."))) {
      return;
    }
    setBusy(true);
    setError(undefined);
    setNote(undefined);
    try {
      await unwrap(api.POST("/v1/owner/auth/password", { body: { enabled } }));
      auth.reload();
      setNote(enabled ? t("Masuk dengan password diaktifkan.") : t("Masuk dengan password dimatikan."));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : t("Perubahan tidak tersimpan. Coba lagi."));
    } finally {
      setBusy(false);
    }
  }

  const state = auth.data;
  const modeLabel =
    state?.mode === "password_oidc"
      ? t("Password dan OIDC")
      : state?.mode === "password"
        ? t("Hanya password")
        : state?.mode === "oidc"
          ? t("Hanya OIDC")
          : t("Belum ada cara masuk");
  return (
    <SectionCard
      icon="lock"
      title={t("Cara masuk")}
      note={t("Server memutuskan metode yang aktif; halaman masuk hanya menampilkan yang diizinkan.")}
    >
      {auth.error && <Failure error={auth.error} />}
      {!state && !auth.error && (
        <p className="loading" role="status">
          {t("Memuat cara masuk…")}
        </p>
      )}
      {state && (
        <div className="stack">
          <dl className="facts">
            <dt>{t("Mode saat ini")}</dt>
            <dd>{modeLabel}</dd>
            <dt>{t("OIDC")}</dt>
            <dd>{state.oidc_enabled ? t("Aktif") : t("Tidak dikonfigurasi di host ini")}</dd>
            <dt>{t("Akun dengan password")}</dt>
            <dd>{state.password_user_count}</dd>
            <dt>{t("Bootstrap pemilik")}</dt>
            <dd>{state.bootstrap_completed ? t("Sudah dijalankan") : t("Belum dijalankan")}</dd>
            <dt>{t("Panjang passphrase")}</dt>
            <dd>{t("{min}–{max} karakter", { min: state.password_min_length, max: state.password_max_length })}</dd>
          </dl>
          <p className="m-0 muted">
            {t("Password hanya bisa dimatikan setelah masuk ulang lewat OIDC pada {minutes} menit terakhir.", {
              minutes: Math.round(state.recent_auth_seconds / 60),
            })}
          </p>
          {error && (
            <p className="failure m-0" role="alert">
              {error}
            </p>
          )}
          {note && (
            <p className="text-good m-0 font-bold" role="status">
              {note}
            </p>
          )}
          <div>
            <Button
              variant={state.password_enabled ? "outline" : "default"}
              disabled={busy || (!state.password_enabled && state.password_user_count === 0)}
              onClick={() => void change(!state.password_enabled)}
            >
              {busy
                ? t("Menyimpan…")
                : state.password_enabled
                  ? t("Matikan masuk dengan password")
                  : t("Aktifkan masuk dengan password")}
            </Button>
          </div>
          {!state.password_enabled && state.password_user_count === 0 && (
            <p className="m-0 muted">
              {t("Belum ada akun berpassword. Jalankan bootstrap di host dulu: python -m ve_api.bootstrap init")}
            </p>
          )}
        </div>
      )}
    </SectionCard>
  );
}
