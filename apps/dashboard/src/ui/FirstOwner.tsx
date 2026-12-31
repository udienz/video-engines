import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError, unwrap } from "../api/client";
import { useT } from "./i18n";
import { Code } from "./parts";

const FAILURES: Record<string, string> = {
  "auth.setup_link_invalid":
    "Tautan ini salah, sudah dipakai, atau lebih dari satu jam. Jalankan make setup-link di komputer server untuk membuat yang baru.",
  "auth.setup_closed": "Akun pertama sudah ada. Muat ulang halaman ini, lalu masuk.",
  "auth.password_policy":
    "Passphrase ditolak. Pakai minimal 15 karakter, jangan memuat nama Anda, dan jangan yang umum dipakai.",
  "auth.rate_limited": "Terlalu banyak percobaan. Tunggu satu menit, lalu coba lagi.",
  "http.422": "Nama pengguna hanya boleh berisi huruf, angka, titik, garis bawah, tanda hubung, dan @.",
};

/** The first account, made with the one-time link the server printed. */
export function FirstOwner({ token }: { token: string }) {
  const t = useT();
  const [name, setName] = useState("");
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string>();
  const differs = repeat !== "" && repeat !== password;

  async function create(event: React.FormEvent) {
    event.preventDefault();
    if (busy || differs) return;
    setBusy(true);
    setFailed(undefined);
    try {
      await unwrap(
        api.POST("/v1/setup/owner", { body: { token, login, display_name: name, password } }),
      );
      // Signed in already. Replacing the address also drops the used token from the history.
      window.location.replace("#/ringkasan");
      window.location.reload();
    } catch (caught) {
      setFailed(caught instanceof ApiError ? (caught.status === 422 ? "http.422" : caught.code) : "http.error");
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={create}>
      <p className="m-0">{t("Buat akun pemilik. Akun ini mengatur semuanya di pemasangan ini.")}</p>
      {failed && (
        <p className="failure m-0" role="alert">
          {t(FAILURES[failed] ?? "Akun tidak terbuat. Coba lagi.")} <Code>{failed}</Code>
        </p>
      )}
      <div className="field">
        <label htmlFor="first-name">{t("Nama Anda")}</label>
        <Input id="first-name" autoComplete="name" maxLength={64} value={name} onChange={(e) => setName(e.target.value)} required />
      </div>
      <div className="field">
        <label htmlFor="first-login">{t("Nama pengguna")}</label>
        <Input id="first-login" autoComplete="username" maxLength={64} value={login} onChange={(e) => setLogin(e.target.value)} required />
      </div>
      <div className="field">
        <label htmlFor="first-password">{t("Passphrase")}</label>
        <Input
          id="first-password"
          type="password"
          autoComplete="new-password"
          minLength={15}
          aria-describedby="first-password-hint"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
        <p id="first-password-hint" className="muted m-0">
          {t("Minimal 15 karakter. Beberapa kata acak lebih mudah diingat.")}
        </p>
      </div>
      <div className="field">
        <label htmlFor="first-repeat">{t("Ulangi passphrase")}</label>
        <Input
          id="first-repeat"
          type="password"
          autoComplete="new-password"
          value={repeat}
          onChange={(e) => setRepeat(e.target.value)}
          aria-invalid={differs}
          aria-describedby="first-repeat-status"
          required
        />
        <p id="first-repeat-status" className="text-warn m-0" role="status">
          {differs && t("Kedua passphrase belum sama.")}
        </p>
      </div>
      <Button type="submit" className="min-h-12" disabled={busy || differs || !name || !login || !password || !repeat}>
        {busy ? t("Membuat akun…") : t("Buat akun dan masuk")}
      </Button>
    </form>
  );
}
