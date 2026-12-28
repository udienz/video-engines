/** Settings → Video protection: the shared logo, its preview, and the check of a suspect video. */
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useCallback, useId, useState } from "react";
import { api, ApiError, csrf, unwrap, type Schemas } from "../../api/client";
import { size, when } from "../format";
import { useResource } from "../hooks";
import { useT } from "../i18n";
import { Code, Failure, Loaded } from "../parts";
import { SectionCard } from "./SectionCard";

type State = Schemas["ProtectionSettings"];

/** Sends a file as the request body; the typed client only sends JSON. */
async function sendFile<T>(method: "PUT" | "POST", path: string, body: Blob, tooLarge: string): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    body,
    credentials: "same-origin",
    headers: { "X-CSRF-Token": csrf(), "Content-Type": body.type || "application/octet-stream" },
  });
  if (response.ok) return (await response.json()) as T;
  const reply = (await response.json().catch(() => null)) as {
    error?: { code?: string; message?: string };
  } | null;
  // A proxy in front of the API refuses a large body with its own page.
  if (response.status === 413 && !reply?.error) throw new ApiError(413, "http.too_large", tooLarge);
  throw new ApiError(
    response.status,
    reply?.error?.code ?? "http.error",
    reply?.error?.message ?? `The API answered ${response.status}`,
  );
}

/** An SVG is drawn to a PNG here, so the server only ever keeps a plain picture. */
async function asPng(file: File): Promise<Blob> {
  if (file.type !== "image/svg+xml") return file;
  const url = URL.createObjectURL(file);
  try {
    const picture = new Image();
    picture.src = url;
    await picture.decode();
    const width = picture.naturalWidth || 1024;
    const height = picture.naturalHeight || 1024;
    const scale = 1024 / Math.max(width, height);
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    canvas.getContext("2d")?.drawImage(picture, 0, 0, canvas.width, canvas.height);
    return await new Promise((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("SVG"))), "image/png"),
    );
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** The logo where the first scene draws it, on an upright and on a wide frame. */
function Preview({ state, width, opacity }: { state: State; width: number; opacity: number }) {
  const t = useT();
  const frames = [
    { key: "portrait", zone: state.portrait, box: "aspect-[9/16] w-32", label: t("Tegak (Shorts)") },
    { key: "landscape", zone: state.landscape, box: "aspect-video w-64 max-w-full", label: t("Mendatar") },
  ];
  return (
    <div className="flex flex-wrap items-end gap-4">
      {frames.map(({ key, zone, box, label }) => (
        <figure key={key} className="m-0 max-w-full">
          <div className={`relative overflow-hidden rounded-md border bg-muted ${box}`}>
            <img
              src={`/api/v1/owner/protection/logo?v=${state.logo?.version}`}
              alt={t("Posisi logo: {shape}", { shape: label })}
              className="absolute h-auto"
              style={{
                left: `${zone.left * 100}%`,
                top: `${zone.top * 100}%`,
                width: `${width * zone.width_scale}%`,
                opacity,
              }}
            />
          </div>
          <figcaption className="muted mt-1 text-sm">{label}</figcaption>
        </figure>
      ))}
    </div>
  );
}

function LogoCard({ width, opacity }: { width?: number; opacity?: number }) {
  const t = useT();
  const id = useId();
  const state = useResource(useCallback(() => unwrap(api.GET("/v1/owner/protection")), []), false);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const [saved, setSaved] = useState(false);

  async function save(limits: State["limits"]) {
    if (!file) return;
    setBusy(true);
    setError(undefined);
    setSaved(false);
    try {
      const picture = await asPng(file);
      if (picture.size > limits.logo_max_bytes) {
        throw new ApiError(
          413,
          "protection.logo_invalid",
          t("Logo lebih besar dari {size}. Perkecil gambarnya.", { size: size(limits.logo_max_bytes) }),
        );
      }
      await sendFile("PUT", "/v1/owner/protection/logo", picture, t("Berkas lebih besar dari batas server perantara."));
      setSaved(true);
      setFile(undefined);
      state.reload();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      icon="shield"
      title={t("Logo bersama")}
      note={t("Satu logo untuk semua brand, digambar pada setiap video sebelum disetujui.")}
    >
      <Loaded resource={state} what={t("logo")}>
        {(data) => (
          <div className="grid gap-4">
            {!data.enabled && (
              <p className="failure" role="alert">
                {t("Proteksi video dimatikan di server, jadi video dipublikasikan tanpa logo.")}{" "}
                <code>VE_MEDIA_PROTECTION</code>
              </p>
            )}
            {data.logo ? (
              <>
                <p className="m-0">
                  {t("Logo versi {version}, disimpan {time}.", {
                    version: data.logo.version,
                    time: when(data.logo.created_at),
                  })}
                </p>
                <Preview state={data} width={width ?? data.width_percent} opacity={opacity ?? data.opacity} />
              </>
            ) : (
              <p className="m-0 font-bold text-warn" role="status">
                {t("Belum ada logo. Video tetap dirender, tetapi belum bisa disetujui atau diunggah.")}
              </p>
            )}
            <div className="field">
              <label htmlFor={id}>{data.logo ? t("Ganti logo") : t("Unggah logo")}</label>
              <Input
                id={id}
                type="file"
                accept="image/png,image/svg+xml"
                aria-describedby={`${id}-help`}
                onChange={(e) => {
                  setFile(e.target.files?.[0]);
                  setSaved(false);
                }}
              />
              <p id={`${id}-help`} className="muted m-0">
                {t("PNG transparan atau SVG, sisi {min} sampai {max} px. Logo baru dipakai untuk video berikutnya; video yang sudah berlogo tidak berubah.", {
                  min: data.limits.logo_min_pixels,
                  max: data.limits.logo_max_pixels,
                })}
              </p>
            </div>
            <div className="actions">
              <Button disabled={busy || !file} onClick={() => void save(data.limits)}>
                {t("Simpan logo")}
              </Button>
              <p className="m-0 font-bold text-good" role="status">
                {busy ? t("Menyimpan…") : saved ? t("Tersimpan.") : ""}
              </p>
            </div>
            {error && <Failure error={error} />}
          </div>
        )}
      </Loaded>
    </SectionCard>
  );
}

function SuspectCard() {
  const t = useT();
  const id = useId();
  const state = useResource(useCallback(() => unwrap(api.GET("/v1/owner/protection")), []), false);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const [result, setResult] = useState<Schemas["Verification"]>();

  async function check() {
    if (!file) return;
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      const limit = state.data?.limits.suspect_max_bytes;
      if (limit && file.size > limit) {
        throw new ApiError(
          413,
          "protection.suspect_too_large",
          t("Berkas lebih besar dari {size}. Kirim potongannya.", { size: size(limit) }),
        );
      }
      setResult(
        await sendFile<Schemas["Verification"]>(
          "POST",
          "/v1/owner/protection/verify",
          file,
          t("Berkas lebih besar dari batas server perantara."),
        ),
      );
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      icon="search"
      title={t("Periksa video mencurigakan")}
      note={t("Bandingkan sebuah berkas dengan semua video berlogo Anda. Berkasnya tidak disimpan.")}
    >
      <div className="grid gap-4">
        <div className="field">
          <label htmlFor={id}>{t("Berkas video")}</label>
          <Input
            id={id}
            type="file"
            accept="video/*"
            aria-describedby={`${id}-help`}
            onChange={(e) => {
              setFile(e.target.files?.[0]);
              setResult(undefined);
              setError(undefined);
            }}
          />
          <p id={`${id}-help`} className="muted m-0">
            {t("Kompresi ulang, ubah ukuran, dan potongan minimal 5 detik bisa dikenali. Pemotongan tepi yang besar, gambar dicermin, diputar, atau ditempel di dalam video lain bisa lolos.")}
          </p>
        </div>
        <div className="actions">
          <Button disabled={busy || !file} onClick={() => void check()}>
            {t("Periksa")}
          </Button>
          <p className="m-0" role="status">
            {busy ? t("Memeriksa…") : ""}
          </p>
        </div>
        {error && <Failure error={error} />}
        {result && (
          <div role="status">
            <p className="m-0 font-bold">
              {result.result === "exact"
                ? t("Berkas yang sama persis dengan milik Anda.")
                : result.result === "candidate"
                  ? t("Mirip dengan video Anda. Tonton keduanya sebelum menyimpulkan.")
                  : t("Tidak ada yang cocok.")}
            </p>
            {result.matches.length > 0 && (
              <ul>
                {result.matches.map((match) => (
                  <li key={match.artifact_id}>
                    {match.title}
                    {match.kind === "candidate" &&
                      ` · ${t("{percent}% cocok, {seconds} detik, mulai detik ke-{start}", {
                        percent: Math.round(match.score * 100),
                        seconds: match.matched_seconds,
                        start: match.starts_at_seconds,
                      })}`}
                  </li>
                ))}
              </ul>
            )}
            <p className="muted m-0 text-sm">
              {t("Kemiripan bukan bukti kepemilikan secara hukum.")} <Code>{result.algorithm}</Code>
            </p>
          </div>
        )}
      </div>
    </SectionCard>
  );
}

/** `width` and `opacity` are the values being edited below, so the preview follows them. */
export function VideoProtection({ width, opacity }: { width?: number; opacity?: number }) {
  return (
    <>
      <LogoCard width={width} opacity={opacity} />
      <SuspectCard />
    </>
  );
}
