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
