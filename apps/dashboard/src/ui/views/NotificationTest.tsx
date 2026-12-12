import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { Icon } from "../icons";
import { Failure } from "../parts";
import { SectionCard } from "./SectionCard";

type Result = Schemas["NotificationTestResult"];

/** What the owner is told for each outcome of a test message. */
function describe(result: Result): { text: string; good: boolean } {
  if (result.outcome === "sent") {
    return { text: `Terkirim lewat ${result.channels.join(", ")}. Cek penerimanya.`, good: true };
  }
  if (result.outcome === "no_channel") {
    return {
      text: "Belum ada saluran. Isi token bot Telegram dan chat penerima, atau alamat webhook, lalu simpan.",
      good: false,
    };
  }
  return {
    text: `Gagal terkirim (${result.error_code}). Periksa token dan chat penerima; pesan uji tidak dicoba lagi.`,
    good: false,
  };
}

/** Sends one test message through the saved notification settings. */
export function NotificationTest() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState<Error>();

  async function send() {
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      setResult(await unwrap(api.POST("/v1/owner/notifications/test")));
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  const shown = result && describe(result);
  return (
    <SectionCard
      icon="bell"
      title="Pesan uji"
      note="Mengirim satu pesan lewat setelan yang sudah tersimpan. Simpan perubahan dulu bila baru mengisinya."
    >
      <div>
        <Button variant="outline" disabled={busy} onClick={() => void send()}>
          <Icon name="bell" size={16} /> {busy ? "Mengirim…" : "Kirim pesan uji"}
        </Button>
      </div>
      <p className={shown?.good ? "text-good font-bold" : "m-0"} role="status">
        {shown?.text}
      </p>
      {error && <Failure error={error} />}
    </SectionCard>
  );
}
