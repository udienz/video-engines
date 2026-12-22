import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap, type Schemas } from "../../api/client";
import { Icon } from "../icons";
import { translate } from "../i18n";
import { Failure } from "../parts";
import { SectionCard } from "./SectionCard";

type Result = Schemas["ImageRouterTestResult"];

/** What the owner is told for each error code of the connection test. */
const ERRORS: Record<string, string> = {
  "image.base_url_missing": "Alamat router gambar belum disimpan.",
  "image.key_missing": "Kunci API router gambar belum disimpan.",
  "image.key_unreadable": "Kunci tersimpan tidak bisa dibuka. Periksa kunci kredensial server.",
  "image.unreachable": "Router tidak bisa dihubungi dari server. Periksa alamatnya.",
  "image.key_rejected": "Router menolak kunci API. Simpan kunci yang benar.",
  "image.http_error": "Router menjawab dengan galat. Periksa alamatnya (biasanya berakhiran /v1).",
  "image.bad_response": "Jawaban router bukan daftar model yang dikenal.",
  "image.model_not_image": "Model tersimpan tidak bisa membuat gambar. Pilih model gambar.",
};

/** Asks the saved image router for its models with the saved key; the key stays on the server. */
export function ImageRouterTest({
  onModels,
  source = "primary",
}: {
  onModels: (models: string[]) => void;
  /** "fallback" tests the optional second provider instead of the main one. */
  source?: "primary" | "fallback";
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState<Error>();

  async function run() {
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      const answer = await unwrap(
        api.POST("/v1/owner/image-router/test", { params: { query: { source } } }),
      );
      setResult(answer);
      if (answer.outcome === "ok") onModels(answer.models);
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  const ok = result?.outcome === "ok";
  return (
    <SectionCard
      icon="link"
      title={
        source === "fallback"
          ? translate("Uji koneksi penyedia gambar cadangan")
          : translate("Uji koneksi router gambar")
      }
      note={
        source === "fallback"
          ? translate("Meminta daftar model ke penyedia gambar cadangan dengan alamat dan kunci yang tersimpan.")
          : translate("Meminta daftar model ke router dengan alamat dan kunci yang tersimpan. Simpan perubahan dulu bila baru mengisinya.")
      }
    >
      <div>
        <Button variant="outline" disabled={busy} onClick={() => void run()}>
          <Icon name="link" size={16} /> {busy ? translate("Menguji…") : translate("Uji koneksi")}
        </Button>
      </div>
      <p className={ok ? "text-good font-bold" : "m-0"} role="status">
        {result &&
          (ok
            ? translate("Tersambung. {count} model tersedia; pilih di kolom model gambar.", { count: result.models.length })
            : translate(ERRORS[result.error_code ?? ""] ?? translate("Gagal ({code}).", { code: result.error_code ?? "" })))}
      </p>
      {error && <Failure error={error} />}
    </SectionCard>
  );
}
