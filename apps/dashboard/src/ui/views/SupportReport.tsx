import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { Icon } from "../icons";
import { useT } from "../i18n";
import { Failure } from "../parts";
import { CopyButton } from "./EditorialClients";
import { SectionCard } from "./SectionCard";

/** One text to give to whoever helps. It is shown first, so the owner sees what leaves. */
export function SupportReport() {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<string>();
  const [error, setError] = useState<Error>();

  async function make() {
    setBusy(true);
    setError(undefined);
    try {
      setReport((await unwrap(api.GET("/v1/owner/support-report"))).text);
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      icon="doc"
      title={t("Laporan masalah")}
      note={t("Ringkasan untuk orang atau agen AI yang membantu Anda. Isinya hanya kode, jumlah, dan status; naskah, nama, alamat, dan kunci tidak ikut.")}
    >
      <div>
        <Button variant="outline" disabled={busy} onClick={() => void make()}>
          <Icon name="doc" size={16} /> {busy ? t("Membuat laporan…") : t("Buat laporan")}
        </Button>
      </div>
      {error && <Failure error={error} />}
      {report && (
        <>
          <textarea
            className="w-full font-mono text-sm"
            aria-label={t("Isi laporan")}
            rows={14}
            readOnly
            value={report}
            onFocus={(event) => event.currentTarget.select()}
          />
          <div className="flex flex-wrap items-center gap-3">
            <CopyButton text={report} label={t("Salin laporan")} />
            <Button asChild variant="outline" className="no-underline">
              <a
                href={`data:text/markdown;charset=utf-8,${encodeURIComponent(report)}`}
                download="video-engines-report.md"
              >
                {t("Unduh laporan")}
              </a>
            </Button>
          </div>
        </>
      )}
    </SectionCard>
  );
}
