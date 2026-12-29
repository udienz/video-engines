import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useKeepFocus, useResource } from "../hooks";
import { Icon } from "../icons";
import { useT } from "../i18n";
import { Code, Failure } from "../parts";
import { UnsavedNote, type Draft } from "../unsaved";
import { ownerOnly } from "./AiConnections";

const PATH = "/v1/owner/model3d-vision-route";

/** What the owner is told for each safe error code of the vision route. */
export const VISION_ERRORS: Record<string, string> = {
  "vision.key_missing": "Kunci API untuk URL ini belum diisi.",
  "vision.key_unreadable": "Kunci tersimpan tidak bisa dibuka. Periksa kunci kredensial server.",
  "vision.unconfigured": "URL dan model visi belum diatur atau tidak valid.",
  "vision.key_rejected": "Router menolak kunci API. Periksa atau ganti kuncinya.",
  "vision.model_unavailable": "Model visi tidak ditemukan di router. Muat daftar model atau isi nama model yang tersedia.",
  "vision.rate_limited": "Router membatasi laju permintaan. Coba lagi beberapa saat lagi.",
  "vision.timeout": "Router tidak menjawab dalam batas waktu. Coba lagi atau periksa koneksinya.",
  "vision.unreachable": "Router tidak bisa dihubungi dari server. Periksa alamatnya.",
  "vision.http_error": "Router menjawab dengan galat. Periksa alamat dan status router.",
  "vision.invalid_response": "Jawaban router tidak sesuai skema JSON yang diminta. Pastikan model mendukung strict JSON dan gambar.",
  "vision.image_check_failed": "Model tidak membaca gambar dengan benar. Pastikan model mendukung input gambar.",
  "vision.output_too_large": "Jawaban router terlalu besar untuk diperiksa. Pilih model lain.",
};

export const VISION_SOURCES: Record<string, string> = {
  dedicated: "Vision Router khusus",
  chat_primary: "Router teks utama bersama",
  legacy_acquire: "Router akuisisi lama",
  unconfigured: "Belum diatur",
};

export const VISION_STATUS: Record<string, [string, string]> = {
  ready: ["Terkonfigurasi", "good"],
  missing: ["Belum lengkap", "warn"],
  invalid: ["Tidak valid", "bad"],
  credential_unreadable: ["Kredensial tidak terbaca", "bad"],
};

/** One dedicated vision connection while it is edited. The key is write-only and never stored here after save. */
export type VisionDraft = { base_url: string; model: string; api_key?: string };

const canonical = (value: string): string | null => {
  try {
    const url = new URL(value.trim());
    url.pathname = url.pathname.replace(/\/+$/, "");
    return url.toString().replace(/\/+$/, "");
  } catch {
    return null;
  }
};

const sameAddress = (left: string, right: string) => {
  const first = canonical(left);
  return first !== null && first === canonical(right);
};

/** The server sends the model pattern; check it before a call. An unreadable pattern blocks nothing. */
const modelAllowed = (pattern: string, model: string): boolean => {
  try {
    return new RegExp(pattern).test(model);
  } catch {
    return true;
  }
};

type Tested = {
  result: Schemas["VisionTestResult"];
  target: string;
  draft: boolean;
  primaryOnly: boolean;
  fallbackCount: number;
};

export function VisionConnection({
  draft,
  onDraft,
}: {
  draft: Draft<VisionDraft> | undefined;
  onDraft: (draft: Draft<VisionDraft> | undefined) => void;
}) {
  const t = useT();
  const heading = useId();
  const field = useId();
  const radioName = useId();
  const route = useResource(useCallback(() => unwrap(api.GET(PATH)), []), false);
  const [models, setModels] = useState<string[]>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string>();
  const [problem, setProblem] = useState<string>();
  const [error, setError] = useState<Error>();
  const [tested, setTested] = useState<Tested>();
  const [confirming, setConfirming] = useState(false);
  const { keep: keepFocus, fallback: noticeRef } = useKeepFocus<HTMLParagraphElement>(busy);
  const deleting = useRef(false);
  const pending = useRef(false);
  const sequence = useRef(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      sequence.current += 1;
    };
  }, []);

  const data = route.data;
  const stored = data?.dedicated ?? null;
  const serverDedicated = data?.mode === "dedicated";
  const dedicatedSelected = Boolean(draft) || serverDedicated;
  const edited: VisionDraft = draft?.value ?? {
    base_url: stored?.base_url ?? "",
    model: stored?.model ?? "",
  };
  const dirty = Boolean(draft && !draft.saved);
  const keySaved = Boolean(stored?.key_present && sameAddress(edited.base_url, stored.base_url));
  const key = edited.api_key?.trim() ?? "";
  const reason = (code: string) => t(VISION_ERRORS[code] ?? "Galat visi ({code}).", { code });

  function invalidate() {
    sequence.current += 1;
    setTested(undefined);
    setProblem(undefined);
    setNotice(undefined);
    setError(undefined);
  }

  async function run(progress: string, action: (stale: () => boolean) => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    const id = ++sequence.current;
    const stale = () => !mounted.current || sequence.current !== id;
    keepFocus();
    setBusy(true);
    setNotice(progress);
    setProblem(undefined);
    setError(undefined);
    setTested(undefined);
    try {
      await action(stale);
    } catch (caught) {
      if (!stale()) {
        setNotice(undefined);
        setError(caught as Error);
      }
    } finally {
      pending.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  function applyDraft(next: VisionDraft) {
    const value: VisionDraft = { base_url: next.base_url, model: next.model };
    if (next.api_key) value.api_key = next.api_key;
    const unchanged =
      data?.mode === "dedicated" &&
      stored &&
      value.base_url === stored.base_url &&
      value.model === stored.model &&
      !value.api_key;
    onDraft(unchanged ? undefined : { value });
  }

  function changeUrl(base_url: string) {
    invalidate();
    setModels(undefined);
    applyDraft({ ...edited, base_url, api_key: undefined });
  }

  function changeKey(api_key: string) {
    invalidate();
    applyDraft({ ...edited, api_key });
  }

  function changeModel(model: string) {
    invalidate();
    applyDraft({ ...edited, model });
  }

  function chooseDedicated() {
    if (dedicatedSelected) return;
    invalidate();
    setModels(undefined);
    onDraft({ value: { base_url: "", model: "" } });
  }

  function chooseInherit() {
    if (!dedicatedSelected) return;
    if (serverDedicated) {
      setConfirming(true);
      return;
    }
    invalidate();
    setModels(undefined);
    onDraft(undefined);
  }

  function discard() {
    invalidate();
    setModels(undefined);
    onDraft(undefined);
    setNotice(t("Perubahan dibuang."));
    noticeRef.current?.focus();
  }

  function loadModels() {
    if (!data || pending.current) return;
    const base_url = edited.base_url.trim();
    if (!base_url) {
      invalidate();
      setProblem(t("Isi URL router dulu."));
      return;
    }
    if (!keySaved && !key) {
      invalidate();
      setProblem(reason("vision.key_missing"));
      return;
    }
    void run(t("Memuat model…"), async (stale) => {
      setModels(undefined);
      const result = await unwrap(
        api.POST(`${PATH}/models`, { body: { base_url, api_key: key || undefined } }),
      );
      if (stale()) return;
      if (result.outcome === "ok") {
        setModels(result.models);
        setNotice(
          t("{count} model tersedia. Ketik untuk mencari atau isi manual.", {
            count: result.models.length,
          }),
        );
      } else {
        const code = result.error_code ?? "vision.http_error";
        setNotice(undefined);
        setProblem(t("Daftar model gagal dimuat ({code}). {reason}", { code, reason: reason(code) }));
      }
    });
  }

  function save() {
    if (!data || pending.current) return;
    const base_url = edited.base_url.trim();
    const model = edited.model.trim();
    if (!base_url || !model) {
      invalidate();
      setProblem(t("Isi URL dan model visi dulu."));
      return;
    }
    if (!modelAllowed(data.model_pattern, model)) {
      invalidate();
      setProblem(t("Nama model visi tidak sesuai pola yang diizinkan."));
      return;
    }
    if (!keySaved && !key) {
      invalidate();
      setProblem(reason("vision.key_missing"));
      return;
    }
    void run(t("Menyimpan…"), async (stale) => {
      await unwrap(api.PUT(PATH, { body: { base_url, model, api_key: key || undefined } }));
      if (stale()) return;
      onDraft({ value: { base_url, model }, saved: true });
      route.reload();
      setNotice(t("Koneksi visi disimpan."));
    });
  }

  function testVision() {
    if (!data || pending.current) return;
    if (!dedicatedSelected) {
      const effective = data.effective;
      const target = effective ? `${effective.base_url} · ${effective.model}` : "";
      const fallbackCount = effective?.fallback_count ?? 0;
      void run(t("Menguji…"), async (stale) => {
        const result = await unwrap(api.POST(`${PATH}/test`));
        if (stale()) return;
        setNotice(undefined);
        setTested({
          result,
          target,
          draft: false,
          primaryOnly: fallbackCount > 0,
          fallbackCount,
        });
      });
      return;
    }
    const base_url = edited.base_url.trim();
    const model = edited.model.trim();
    if (!base_url || !model) {
      invalidate();
      setProblem(t("Isi URL dan model visi dulu."));
      return;
    }
    if (!modelAllowed(data.model_pattern, model)) {
      invalidate();
      setProblem(t("Nama model visi tidak sesuai pola yang diizinkan."));
      return;
    }
    if (!keySaved && !key) {
      invalidate();
      setProblem(reason("vision.key_missing"));
      return;
    }
    const target = `${base_url} · ${model}`;
    const isDraft = dirty || !stored || data.mode !== "dedicated";
    void run(t("Menguji…"), async (stale) => {
      const result = await unwrap(
        api.POST(`${PATH}/test`, { body: { base_url, model, api_key: key || undefined } }),
      );
      if (stale()) return;
      setNotice(undefined);
      setTested({
        result,
        target,
        draft: isDraft,
        primaryOnly: false,
        fallbackCount: 0,
      });
    });
  }

  function clearRoute() {
    if (pending.current) return;
    void run(t("Menghapus…"), async (stale) => {
      await unwrap(api.DELETE(PATH));
      if (stale()) return;
      onDraft(undefined);
      setModels(undefined);
      route.reload();
      setNotice(t("Koneksi visi khusus dihapus. Visi memakai router teks bersama."));
    });
  }

  const targetLine = !dedicatedSelected
    ? data?.effective
      ? t("Rute tersimpan: {target} ({source}).", {
          target: `${data.effective.base_url} · ${data.effective.model}`,
          source: t(VISION_SOURCES[data.effective.source] ?? data.effective.source),
        })
      : t("Rute tersimpan belum terkonfigurasi.")
    : dirty || !stored || data?.mode !== "dedicated"
      ? edited.base_url.trim() && edited.model.trim()
        ? t("Isian formulir (belum disimpan): {target}.", {
            target: `${edited.base_url.trim()} · ${edited.model.trim()}`,
          })
        : t("Isi URL dan model visi untuk menguji.")
      : t("Rute tersimpan: {target}.", { target: `${stored.base_url} · ${stored.model}` });
  const fallbackNote =
    !dedicatedSelected && (data?.effective?.fallback_count ?? 0) > 0
      ? t("Hanya router utama yang diuji; {count} router cadangan tidak diuji.", {
          count: data!.effective!.fallback_count,
        })
      : "";

  const header = (
    <>
      <h3 id={heading} className="m-0 flex items-center gap-2">
        <Icon name="key" size={19} />
        {t("Koneksi visi")}
      </h3>
      <p className="muted mt-0 mb-3">
        {t("Pemeriksaan gambar dan model 3D memakai koneksi ini. Tanpa koneksi khusus, visi memakai router teks bersama dan pengaturan warisannya.")}
      </p>
    </>
  );

  if (ownerOnly(route.error)) {
    return (
      <section className="panel mt-4" aria-labelledby={heading}>
        {header}
        <p className="muted m-0">{t("Hanya pemilik yang bisa melihat dan mengubah koneksi visi.")}</p>
      </section>
    );
  }

  return (
    <section className="panel mt-4" aria-labelledby={heading}>
      {header}
      {route.error && (
        <>
          <Failure error={route.error} />
          <Button variant="outline" type="button" onClick={route.reload}>
            {t("Coba lagi")}
          </Button>
        </>
      )}
      {!data && !route.error && (
        <p className="loading" role="status">
          {t("Memuat koneksi visi…")}
        </p>
      )}
      {data && (
        <form
          aria-label={t("Koneksi visi")}
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          <fieldset disabled={busy} className="grid min-w-0 gap-3">
            <fieldset className="m-0 grid gap-1 border-0 p-0">
              <legend className="mb-1 font-bold">{t("Mode koneksi visi")}</legend>
              <label className="flex min-h-11 items-center gap-2.5">
                <input
                  type="radio"
                  name={radioName}
                  className="size-5"
                  checked={!dedicatedSelected}
                  onChange={chooseInherit}
                />
                {t("Warisi router teks bersama")}
              </label>
              <label className="flex min-h-11 items-center gap-2.5">
                <input
                  type="radio"
                  name={radioName}
                  className="size-5"
                  checked={dedicatedSelected}
                  onChange={chooseDedicated}
                />
                {t("Pakai router visi khusus")}
              </label>
            </fieldset>
            <p className="muted m-0 text-sm">
              {dedicatedSelected
                ? t("Hanya pertanyaan gambar yang memakai URL, kunci, dan model ini. Penulisan resep teks tetap memakai router teks bersama.")
                : t("Pertanyaan gambar memakai router teks utama dan pengaturan warisan di bawah.")}
            </p>
            <dl className="facts">
              <dt>{t("URL router efektif")}</dt>
              <dd>
                {data.effective ? (
                  <Code>{data.effective.base_url}</Code>
                ) : (
                  <span className="muted">{t("Tidak tersedia")}</span>
                )}
              </dd>
              <dt>{t("Model efektif")}</dt>
              <dd>
                {data.effective ? (
                  <Code>{data.effective.model}</Code>
                ) : (
                  <span className="muted">{t("Tidak tersedia")}</span>
                )}
              </dd>
              <dt>{t("Sumber")}</dt>
              <dd>
                {data.effective
                  ? t(VISION_SOURCES[data.effective.source] ?? data.effective.source)
                  : t(VISION_SOURCES.unconfigured)}
              </dd>
              <dt>{t("Status konfigurasi")}</dt>
              <dd>
                <span className={`badge ${VISION_STATUS[data.status]?.[1] ?? "plain"}`}>
                  {t(VISION_STATUS[data.status]?.[0] ?? data.status)}
                </span>
              </dd>
            </dl>
            {data.error_code && (
              <p className="text-warn m-0 font-bold" role="status">
                {reason(data.error_code)}
              </p>
            )}
            {dedicatedSelected && (
              <div className="grid min-w-0 gap-3 lg:grid-cols-[3fr_2fr_3fr]">
                <div className="grid min-w-0 content-start gap-1.5">
                  <label htmlFor={`${field}-url`} className="font-bold">
                    {t("URL router")}
                  </label>
                  <Input
                    id={`${field}-url`}
                    type="url"
                    inputMode="url"
                    required
                    autoComplete="off"
                    spellCheck={false}
                    maxLength={data.url_limit}
                    placeholder="https://…/v1"
                    value={edited.base_url}
                    onChange={(event) => changeUrl(event.target.value)}
                  />
                </div>
                <div className="grid min-w-0 content-start gap-1.5">
                  <label htmlFor={`${field}-key`} className="font-bold">
                    {t("Kunci API untuk URL ini")}
                  </label>
                  <Input
                    id={`${field}-key`}
                    type="password"
                    autoComplete="new-password"
                    spellCheck={false}
                    required={!keySaved}
                    maxLength={data.key_limit}
                    aria-describedby={`${field}-key-note`}
                    placeholder={keySaved ? "••••••••" : undefined}
                    value={edited.api_key ?? ""}
                    onChange={(event) => changeKey(event.target.value)}
                  />
                  <span id={`${field}-key-note`} className="muted text-sm">
                    {keySaved
                      ? t("Kunci tersimpan. Isi hanya untuk menggantinya.")
                      : t("Isi kunci untuk URL ini. Setelah disimpan, nilainya tidak ditampilkan lagi.")}
                  </span>
                </div>
                <div className="grid min-w-0 content-start gap-1.5">
                  <label htmlFor={`${field}-model`} className="font-bold">
                    {t("Model visi")}
                  </label>
                  <Input
                    id={`${field}-model`}
                    required
                    autoComplete="off"
                    spellCheck={false}
                    list={`${field}-models`}
                    value={edited.model}
                    onChange={(event) => changeModel(event.target.value)}
                  />
                  <datalist id={`${field}-models`}>
                    {models?.map((model) => (
                      <option key={model} value={model} />
                    ))}
                  </datalist>
                  <span className="muted text-sm">
                    {models
                      ? t("{count} model tersedia. Ketik untuk mencari atau isi manual.", {
                          count: models.length,
                        })
                      : t("Tekan Muat model untuk memuat daftar model, atau isi nama model secara manual.")}
                  </span>
                  <div>
                    <Button type="button" variant="outline" onClick={loadModels}>
                      <Icon name="link" size={16} /> {t("Muat model")}
                    </Button>
                  </div>
                </div>
              </div>
            )}
            <p className="muted m-0 text-sm">
              {targetLine}
              {fallbackNote ? ` ${fallbackNote}` : ""}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" onClick={testVision}>
                <Icon name="link" size={16} /> {t("Tes model visi")}
              </Button>
              {dedicatedSelected && (
                <>
                  <Button type="submit" disabled={!dirty}>
                    <Icon name="save" size={16} /> {t("Simpan koneksi")}
                  </Button>
                  {dirty && (
                    <Button type="button" variant="outline" onClick={discard}>
                      <Icon name="undo" size={16} /> {t("Buang perubahan")}
                    </Button>
                  )}
                  {serverDedicated && (
                    <Button
                      type="button"
                      variant="danger"
                      aria-label={t("Hapus koneksi visi khusus")}
                      onClick={() => setConfirming(true)}
                    >
                      <Icon name="trash" size={16} /> {t("Hapus…")}
                    </Button>
                  )}
                </>
              )}
            </div>
          </fieldset>
          <UnsavedNote show={dirty} />
          <p
            ref={noticeRef}
            tabIndex={-1}
            className={`m-0 font-bold ${busy ? "muted" : "text-good"}`}
            role="status"
          >
            {notice}
          </p>
          {problem && (
            <p className="failure" role="alert">
              {problem}
            </p>
          )}
          {error &&
            (error instanceof ApiError && error.code in VISION_ERRORS ? (
              <p className="failure" role="alert">
                {reason(error.code)} <Code>{error.code}</Code>
              </p>
            ) : (
              <Failure error={error} />
            ))}
          {tested && (
            <div>
              {(() => {
                const verified = tested.result.outcome === "ok" && tested.result.vision_verified;
                const code = tested.result.error_code ?? "vision.invalid_response";
                return (
                  <>
                    <p
                      className={`m-0 font-bold ${verified ? "text-good" : "failure"}`}
                      role={verified ? "status" : "alert"}
                    >
                      {verified
                        ? t("Terverifikasi dalam {ms} ms: {model} membaca gambar dengan benar.", {
                            ms: tested.result.latency_ms,
                            model: tested.result.model,
                          })
                        : t("Gagal dalam {ms} ms ({code}). {reason}", {
                            ms: tested.result.latency_ms,
                            code,
                            reason: reason(code),
                          })}
                    </p>
                    <p className="muted m-0 text-sm">
                      {tested.draft
                        ? t("Isian belum disimpan: {target}", { target: tested.target })
                        : tested.target
                          ? t("Rute tersimpan: {target}", { target: tested.target })
                          : t("Rute tersimpan belum terkonfigurasi.")}
                      {" · "}
                      {t("Sumber: {source}", {
                        source: t(VISION_SOURCES[tested.result.source] ?? tested.result.source),
                      })}
                      {tested.primaryOnly
                        ? ` · ${t("Hanya router utama yang diuji; {count} router cadangan tidak diuji.", {
                            count: tested.fallbackCount,
                          })}`
                        : ""}
                    </p>
                  </>
                );
              })()}
            </div>
          )}
        </form>
      )}
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent
          onCloseAutoFocus={(event) => {
            if (!deleting.current) return;
            deleting.current = false;
            event.preventDefault();
            noticeRef.current?.focus();
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>{t("Hapus koneksi visi khusus?")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("URL, model, dan kunci visi khusus dihapus. Pertanyaan gambar kembali memakai router teks bersama.")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="min-h-11">{t("Batal")}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                deleting.current = true;
                setConfirming(false);
                clearRoute();
              }}
            >
              <Icon name="trash" size={16} /> {t("Hapus dan pakai warisan")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
