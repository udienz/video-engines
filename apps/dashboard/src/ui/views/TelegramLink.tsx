import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { translate } from "../i18n";
import { Failure } from "../parts";
import { SectionCard } from "./SectionCard";

/** Links the owner's Telegram account so notification buttons act on their behalf. */
export function TelegramLink() {
  const links = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/telegram")), []),
    false,
  );
  const [code, setCode] = useState<Schemas["LinkCode"]>();
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);

  async function create() {
    setBusy(true);
    setError(undefined);
    try {
      setCode(await unwrap(api.POST("/v1/owner/telegram/link-code")));
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: number) {
    setBusy(true);
    setError(undefined);
    try {
      await unwrap(
        api.DELETE("/v1/owner/telegram/{telegram_user_id}", {
          params: { path: { telegram_user_id: id } },
        }),
      );
      setCode(undefined);
      links.reload();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      icon="user"
      title={translate("Tautan Telegram")}
      note={translate(
        "Hubungkan akun Telegram Anda supaya tombol Coba lagi pada notifikasi bertindak atas nama Anda. Tautan bisa dicabut kapan saja.",
      )}
    >
      <div className="stack">
        <div>
          <Button variant="outline" disabled={busy} onClick={() => void create()}>
            <Icon name="user" size={16} />{" "}
            {busy ? translate("Menyiapkan…") : translate("Buat kode tautan")}
          </Button>
        </div>
        {code && (
          <div className="stack">
            <p className="m-0">
              {translate(
                "Kirim perintah ini ke bot dari chat yang menerima notifikasi dalam 10 menit:",
              )}
            </p>
            <code className="select-all">{code.command}</code>
            <p className="muted m-0">
              {translate("Kode berlaku sampai {time}.", {
                time: new Date(code.expires_at).toLocaleTimeString(),
              })}
            </p>
          </div>
        )}
        {links.data?.telegram_user_ids.length ? (
          <div className="stack">
            <p className="m-0">{translate("Akun tertaut")}</p>
            {links.data.telegram_user_ids.map((id) => (
              <div key={id} className="flex items-center gap-2">
                <span className="font-bold">{id}</span>
                <Button variant="ghost" disabled={busy} onClick={() => void revoke(id)}>
                  {translate("Putuskan")}
                </Button>
              </div>
            ))}
          </div>
        ) : (
          <p className="muted m-0">{translate("Belum ada akun Telegram yang tertaut.")}</p>
        )}
        {(error ?? links.error) && <Failure error={(error ?? links.error) as Error} />}
      </div>
    </SectionCard>
  );
}
