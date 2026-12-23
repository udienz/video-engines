import { useRef, useState } from "react";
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
import { api, unwrap, type Schemas } from "../../api/client";
import { useKeepFocus } from "../hooks";
import { Icon } from "../icons";
import { useT } from "../i18n";
import { Badge, Failure } from "../parts";
import { UnsavedNote, type Draft } from "../unsaved";
import { ConnectionFields, connectionBody, type Connection } from "./ConnectionFields";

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

export type ImageDrafts = Partial<Record<"primary" | "fallback", Draft<Connection>>>;

/** One image connection: tested as typed, saved in one request. */
export function ImageConnection({
  source,
  config,
  reload,
  draft,
  onDraft,
}: {
  source: "primary" | "fallback";
  config: Schemas["ImageSettings"];
  reload: () => void;
  draft: Draft<Connection> | undefined;
  onDraft: (draft: Draft<Connection> | undefined) => void;
}) {
  const t = useT();
  const stored = config[source];
  const [models, setModels] = useState<string[]>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string>();
  const [problem, setProblem] = useState<string>();
  const [error, setError] = useState<Error>();
  const { keep: keepFocus, fallback: noticeRef } = useKeepFocus<HTMLParagraphElement>(busy);
  const deleting = useRef(false);
  const edited: Connection = draft?.value ?? { base_url: stored.base_url, model: stored.model };
  const value: Connection = { ...edited, models };
  const dirty = Boolean(draft && !draft.saved);
  const keySaved =
    stored.key_present &&
    value.base_url.trim().replace(/\/+$/, "") === stored.base_url.replace(/\/+$/, "");
  const set = Boolean(stored.base_url || stored.model || stored.key_present);
  const ready = Boolean(stored.base_url && stored.model && stored.key_present);
  const params = { path: { source } };

  async function run(progress: string, action: () => Promise<void>) {
    keepFocus();
    setBusy(true);
    setNotice(progress);
    setProblem(undefined);
    setError(undefined);
    try {
      await action();
    } catch (caught) {
      setNotice(undefined);
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  const test = () =>
    run(t("Menguji…"), async () => {
      const result = await unwrap(
        api.POST("/v1/owner/image-router/test", {
          params: { query: { source } },
          body: connectionBody(value),
        }),
      );
      if (result.outcome === "ok") {
        setModels(result.models);
        setNotice(t("Tersambung. {count} model tersedia.", { count: result.models.length }));
      } else {
        const code = result.error_code ?? "";
        setNotice(undefined);
        setProblem(t(ERRORS[code] ?? "Gagal ({code}).", { code }));
      }
    });

  const save = () =>
    run(t("Menyimpan…"), async () => {
      await unwrap(api.PUT("/v1/owner/image-routes/{source}", { params, body: connectionBody(value) }));
      onDraft({ value: { base_url: value.base_url, model: value.model }, saved: true });
      reload();
      setNotice(t("Tersimpan."));
    });

  const clear = () =>
    run(t("Menghapus…"), async () => {
      await unwrap(api.DELETE("/v1/owner/image-routes/{source}", { params }));
      onDraft(undefined);
      setModels(undefined);
      reload();
      setNotice(t("Dihapus."));
    });

  const edit = (patch: Partial<Connection>) => {
    setNotice(undefined);
    setProblem(undefined);
    setError(undefined);
    if ("models" in patch) setModels(patch.models);
    const next = { ...edited, ...patch };
    delete next.models;
    const same = next.base_url === stored.base_url && next.model === stored.model && !next.api_key;
    onDraft(same ? undefined : { value: next });
  };

  const discard = () => {
    onDraft(undefined);
    setModels(undefined);
    setProblem(undefined);
    setError(undefined);
    setNotice(t("Perubahan dibuang."));
    // The button that had the focus is gone afterwards.
    noticeRef.current?.focus();
  };

  const label = source === "primary" ? t("AI gambar") : t("Penyedia gambar cadangan");
  return (
    <form
      aria-label={label}
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <fieldset disabled={busy} className="grid min-w-0 gap-3">
        {(source === "primary" || set) && (
          <div>
            <Badge value={ready ? "ready" : stored.key_present ? "incomplete" : "credential_missing"} />
          </div>
        )}
        <ConnectionFields
          value={value}
          keySaved={keySaved}
          urlLimit={config.url_limit}
          keyLimit={config.key_limit}
          modelPattern={config.model_pattern}
          onChange={edit}
          onTest={() => void test()}
        >
          <Button type="submit" disabled={!dirty}>
            <Icon name="save" size={16} /> {t("Simpan koneksi")}
          </Button>
          {dirty && (
            <Button type="button" variant="outline" onClick={discard}>
              <Icon name="undo" size={16} /> {t("Buang perubahan")}
            </Button>
          )}
          {set && (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button type="button" variant="danger" aria-label={t("Hapus {label}", { label })}>
                  <Icon name="trash" size={16} /> {t("Hapus…")}
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent
                // The closing dialog would return the focus to its trigger, which a delete removes.
                onCloseAutoFocus={(event) => {
                  if (!deleting.current) return;
                  deleting.current = false;
                  event.preventDefault();
                  noticeRef.current?.focus();
                }}
              >
                <AlertDialogHeader>
                  <AlertDialogTitle>{t("Hapus {label}?", { label })}</AlertDialogTitle>
                  <AlertDialogDescription>
                    {source === "primary"
                      ? t("Studio berhenti membuat gambar AI lewat router ini. URL, model, dan kunci dihapus.")
                      : t("Runner tidak punya cadangan bila penyedia utama gagal. URL, model, dan kunci dihapus.")}
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel className="min-h-11">{t("Batal")}</AlertDialogCancel>
                  <AlertDialogAction
                    variant="destructive"
                    onClick={() => {
                      deleting.current = true;
                      void clear();
                    }}
                  >
                    <Icon name="trash" size={16} /> {t("Hapus")}
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
        </ConnectionFields>
      </fieldset>
      <UnsavedNote show={dirty} />
      <p ref={noticeRef} tabIndex={-1} className={`m-0 font-bold ${busy ? "muted" : "text-good"}`} role="status">{notice}</p>
      {problem && <p className="failure" role="alert">{problem}</p>}
      {error && <Failure error={error} />}
    </form>
  );
}
