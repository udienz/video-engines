import { useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "../../api/client";

import { translate } from "../i18n";
import { Code, Failure, ReasonAction } from "../parts";
import { useAct } from "../useAct";
import { size, when } from "../format";
import {
  artifactUrl,
  contentTypeOf,
  dimensionLabel,
  inLocale,
  scienceLabel,
  sha256Of,
  uploadObject,
  versionContentUrl,
  versionStatusLabel,
  versionTone,
  type AssetDetail,
  type Validation,
  type VersionDetail,
} from "./api";
import { Facts, VaBadge } from "./parts";
import { Paged } from "../Paged";

const WORK = "/v1/owner/visual-assets/work";

/** The review of one version: what it is, what was checked, and what may be done to it. */
/** A maker as people read it: the owner, not their hashed account id. */
function personText(value: string): string {
  return value.startsWith("user:") ? translate("Pemilik") : value;
}

function person(value: string) {
  const text = personText(value);
  if (!value.startsWith("user:")) return <Code key="by">{text}</Code>;
  return (
    <details key="by">
      <summary>{text}</summary>
      <Code>{value}</Code>
    </details>
  );
}

export function VersionPanel({
  version,
  changed,
  onPick,
}: {
  version: VersionDetail;
  changed: () => void;
  onPick?: () => void;
}) {
  const { busy, error, run } = useAct(changed);
  const validations = version.validations ?? [];

  return (
    <div className="grid gap-3">
      <div className="va-row">
        <h3 className="m-0">{translate("Versi {version}", { version: version.version })}</h3>
        <VaBadge label={versionStatusLabel(version.status)} tone={versionTone(version.status)} />
        <Code>{formatLabelOf(version.format)}</Code>
        {onPick && (
          <Button variant="outline" type="button" onClick={onPick}>
            {translate("Pakai untuk perbandingan")}
          </Button>
        )}
      </div>

      <Facts
        rows={[
          [translate("Dibuat"), when(version.created_at)],
          [translate("Oleh"), person(version.created_by)],
          [
            "sha256",
            <details key="sha">
              <summary>{translate("Lihat sha256")}</summary>
              <Code>{version.sha256}</Code>
            </details>,
          ],
          [
            translate("Berkas"),
            <a key="file" href={versionContentUrl(version.id)} target="_blank" rel="noreferrer">
              {translate("Unduh {format}", { format: formatLabelOf(version.format) })}
            </a>,
          ],
          ...scienceRows(version),
          ...generatedRows(version),
          ...sourceRows(version),
          ...(version.reason ? ([[translate("Alasan"), version.reason]] as [string, string][]) : []),
          ...(version.approved_by
            ? ([
                [
                  translate("Disetujui"),
                  translate(
                    "{when} oleh {by}",
                    { when: when(version.approved_at), by: personText(version.approved_by) },
                  ),
                ],
              ] as [string, string][])
            : []),
        ]}
      />

      {(version.files ?? []).length > 0 && (
        <Paged items={(version.files ?? [])}>
          {(shown) => (
            <div className="scroll" role="region" aria-label={translate("Berkas versi")} tabIndex={0}>
              <table className="w-full text-sm">
                <caption className="visually-hidden">{translate("Berkas versi")}</caption>
                <thead>
                  <tr>
                    <th scope="col">{translate("Peran")}</th>
                    <th scope="col">{translate("Jalur")}</th>
                    <th scope="col">{translate("Ukuran")}</th>
                    <th scope="col">sha256</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((file) => (
                    <tr key={file.artifact_id}>
                      <td>{translate(FILE_ROLE[file.role] ?? file.role)}</td>
                      <td>
                        <a href={artifactUrl(file.artifact_id)} target="_blank" rel="noreferrer">
                          <Code>{file.relative_path}</Code>
                        </a>
                      </td>
                      <td>{size(file.bytes)}</td>
                      <td>
                        <Code>{file.sha256.slice(0, 16)}…</Code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Paged>
      )}

      <div className="actions">
        {version.source && version.source.verification_status !== "verified" && (
          <Button
            variant="outline"
            type="button"
            disabled={busy}
            aria-label={`${translate("Verifikasi sumber")} ${translate("versi {version}", { version: version.version })}`}
            onClick={() =>
              void run(() =>
                unwrap(
                  api.POST("/v1/owner/visual-assets/versions/{version_id}/verify-source", {
                    params: { path: { version_id: version.id } },
                    body: { reason: translate("Diputuskan pemilik") },
                  }),
                ),
              )
            }
          >
            {translate("Verifikasi sumber")}
          </Button>
        )}
        <Button
            variant="outline"
            type="button"
            disabled={busy}
            aria-label={`${translate("Setujui")} ${translate("versi {version}", { version: version.version })}`}
            onClick={() =>
              void run(() =>
                unwrap(
                  api.POST("/v1/owner/visual-assets/versions/{version_id}/approve", {
                    params: { path: { version_id: version.id } },
                    body: { reason: translate("Diputuskan pemilik") },
                  }),
                ),
              )
            }
          >
            {translate("Setujui")}
          </Button>
        <ReasonAction
          label={translate("Karantina")}
          subject={translate("versi {version}", { version: version.version })}
          required={false}
          run={(reason) =>
            unwrap(
              api.POST("/v1/owner/visual-assets/versions/{version_id}/quarantine", {
                params: { path: { version_id: version.id } },
                body: { reason: reason || translate("Diputuskan pemilik") },
              }),
            )
          }
          done={changed}
        />
        <ReasonAction
          label={translate("Usangkan")}
          subject={translate("versi {version}", { version: version.version })}
          required={false}
          run={(reason) =>
            unwrap(
              api.POST("/v1/owner/visual-assets/versions/{version_id}/deprecate", {
                params: { path: { version_id: version.id } },
                body: { reason: reason || translate("Diputuskan pemilik") },
              }),
            )
          }
          done={changed}
        />
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void run(() =>
              unwrap(
                api.POST("/v1/owner/visual-assets/versions/{version_id}/checksum", {
                  params: { path: { version_id: version.id } },
                }),
              ),
            )
          }
        >
          {translate("Verifikasi sha256")}
        </Button>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void run(() =>
              unwrap(
                api.POST(`${WORK}/versions/{version_id}/validate`, {
                  params: { path: { version_id: version.id } },
                }),
              ),
            )
          }
        >
          {translate("Antrekan validasi ulang")}
        </Button>
      </div>
      {error && <Failure error={error} onRetry={changed} />}

      <h4 className="m-0">{translate("Validasi teknis")}</h4>
      {validations.length === 0 ? (
        <p className="muted m-0">{translate("Belum ada catatan validasi untuk versi ini.")}</p>
      ) : (
        <ValidationList validations={validations} />
      )}
    </div>
  );
}

const FILE_ROLE: Record<string, string> = {
  source: "Berkas asli",
  model: "Versi untuk render",
  image: "Versi untuk render",
  preview: "Pratinjau",
};

const SOURCE_STATUS: Record<string, string> = {
  verified: "Terverifikasi",
  unverified: "Belum diverifikasi",
  rejected: "Ditolak",
};

/** Where the bytes came from: what to check before verifying, and whether someone did. */
function sourceRows(version: VersionDetail): [string, ReactNode][] {
  const source = version.source;
  if (!source) return [[translate("Sumber"), translate("Tidak dicatat")]];
  const url = source.source_url;
  return [
    [
      translate("Sumber"),
      url?.startsWith("https://") ? (
        <a key="source" href={url} target="_blank" rel="noreferrer" className="break-all">
          {url}
        </a>
      ) : (
        (url ?? source.creator ?? translate("Tidak dicatat"))
      ),
    ],
    ...(source.creator && url ? ([[translate("Pembuat"), source.creator]] as [string, string][]) : []),
    [
      translate("Lisensi"),
      source.license_url?.startsWith("https://") ? (
        <a key="license" href={source.license_url} target="_blank" rel="noreferrer">
          {source.license_id ?? source.license_url}
        </a>
      ) : (
        (source.license_id ?? translate("Tidak dicatat"))
      ),
    ],
    ...(source.attribution
      ? ([[translate("Atribusi"), source.attribution]] as [string, string][])
      : []),
    [
      translate("Status sumber"),
      translate(SOURCE_STATUS[source.verification_status] ?? source.verification_status),
    ],
  ];
}

type Science = {
  domain?: string;
  dimension?: string;
  type?: string;
  accuracy?: string;
  limitations?: { id: string; en: string };
};

/** What the scientific library says about its entry: subject, how true it is, and its limits. */
function scienceRows(version: VersionDetail): [string, ReactNode][] {
  const science = version.manifest?.science as Science | undefined;
  if (!science) return [];
  const rows: [string, string | undefined][] = [
    [translate("Bidang"), science.domain && scienceLabel(science.domain)],
    [translate("Jenis"), science.type && scienceLabel(science.type)],
    [translate("Dimensi"), science.dimension && dimensionLabel(science.dimension)],
    [translate("Akurasi"), science.accuracy && scienceLabel(science.accuracy)],
    [translate("Batasan"), science.limitations && inLocale(science.limitations)],
  ];
  return rows.filter((row): row is [string, string] => Boolean(row[1]));
}

type Generated = {
  type: string;
  model: string;
  prompt: string;
  video_id: string;
  used: boolean;
  rights: "clear" | "unclear";
};

/** An AI picture says so, with what made it and why it may not be offered to a new video. */
function generatedRows(version: VersionDetail): [string, ReactNode][] {
  const made = version.manifest?.generated as Generated | undefined;
  if (!made) return [];
  // An owner may approve a picture whatever its record says; then it is offered.
  const offered = version.status === "approved" && version.source?.verification_status === "verified";
  return [
    [translate("Jenis"), scienceLabel(made.type)],
    [translate("Model AI"), made.model],
    ...(made.prompt ? ([[translate("Prompt"), made.prompt]] as [string, string][]) : []),
    [
      translate("Dibuat untuk"),
      <a key="video" href={`#/studio/${encodeURIComponent(made.video_id)}`}>
        {made.video_id}
      </a>,
    ],
    ...(offered
      ? []
      : made.rights === "unclear"
      ? ([
          [
            translate("Hak pakai"),
            translate("Ketentuan model ini belum jelas, jadi gambar ini tidak ditawarkan ke video baru."),
          ],
        ] as [string, string][])
      : !made.used
        ? ([
            [
              translate("Pemakaian"),
              translate("Tidak dipakai di videonya, jadi tidak ditawarkan ke video baru."),
            ],
          ] as [string, string][])
        : []),
  ];
}

const RESULT_LABEL: Record<string, string> = {
  pass: "Lolos",
  fail: "Gagal",
  warn: "Perlu diperiksa",
};

/**
 * The latest answer per kind of check, one line each, with the repeats folded away. A version's
 * bytes never change, so 488 identical rows per version said nothing the first row did not.
 */
function ValidationList({ validations }: { validations: Validation[] }) {
  const newest = new Map<string, Validation>();
  for (const item of validations) newest.set(item.kind, item);
  const current = [...newest.values()];
  const history = validations.filter((item) => !current.includes(item)).reverse();
  return (
    <>
      <ul className="va-checks">
        {current.map((item) => (
          <li key={item.id} className={item.result === "pass" ? "good" : item.result === "fail" ? "bad" : "warn"}>
            <strong>
              {item.kind} · {translate(RESULT_LABEL[item.result] ?? item.result)}
            </strong>{" "}
            <span className="muted">
              {when(item.created_at)} · {item.validator_version}
            </span>
            <br />
            <span>{validationSummary(item.detail ?? {})}</span>
            <RigReport report={item.detail?.humanoid} />
          </li>
        ))}
      </ul>
      {history.length > 0 && (
        <details className="advanced">
          <summary>{translate("Riwayat validasi sebelumnya ({count})", { count: history.length })}</summary>
          <ul className="va-checks">
            {history.map((item) => (
              <li key={item.id}>
                <span className="muted">
                  {when(item.created_at)} · {item.kind} · {translate(RESULT_LABEL[item.result] ?? item.result)} ·{" "}
                  {item.validator_version}
                </span>
                <br />
                <span>{validationSummary(item.detail ?? {})}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

/** What a model with a skeleton can play, or why it cannot draw a person. */
function RigReport({ report }: { report: unknown }) {
  if (typeof report !== "object" || report === null) return null;
  const rig = report as { issue?: string; message?: string; joints?: number; clips?: Record<string, number>; missing?: string[]; slots?: string[] };
  if (rig.issue)
    return (
      <p className="m-0">
        {translate("Tidak bisa dipakai sebagai karakter:")} <span translate="no">{rig.message || rig.issue}</span>
      </p>
    );
  return (
    <p className="m-0">
      {translate("{joints} tulang. Gerakan: {clips}.", {
        joints: rig.joints ?? 0,
        clips: Object.keys(rig.clips ?? {}).join(", "),
      })}{" "}
      {(rig.missing ?? []).length > 0 &&
        translate("Tidak ada: {missing}. Adegan yang memerlukannya memakai karakter bawaan.", {
          missing: (rig.missing ?? []).join(", "),
        })}{" "}
      <a href="#/visual-assets/characters">{translate("Pilih sebagai karakter")}</a>
    </p>
  );
}

/** What a check measured, in the words an owner reads, not a JSON blob. */
function validationSummary(detail: Record<string, unknown>): string {
  const parts: string[] = [];
  if (typeof detail.width === "number" && typeof detail.height === "number") {
    parts.push(`${detail.width}×${detail.height}`);
  }
  if (typeof detail.frames === "number") parts.push(`${detail.frames} frame`);
  if (typeof detail.bytes === "number") parts.push(size(detail.bytes));
  if (typeof detail.format === "string") parts.push(detail.format.toUpperCase());
  if (typeof detail.message === "string") parts.push(detail.message);
  return parts.length > 0 ? parts.join(", ") : translate("Tidak ada ukuran yang dicatat.");
}

/** The format an owner reads: the extension in capitals. */
function formatLabelOf(name: string) {
  return (name ?? "?").toUpperCase();
}

/**
 * A new version of an existing asset, registered from a file in the browser.
 * The bytes go in first, under their own hash; the version names that artifact.
 */
export function RevisionForm({ asset, done }: { asset: AssetDetail; done: () => void }) {
  const field = useId();
  const [file, setFile] = useState<File>();
  const [reason, setReason] = useState("");
  const [progress, setProgress] = useState<string>();
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);

  async function submit() {
    if (!file) return;
    setBusy(true);
    setError(undefined);
    try {
      setProgress(translate("Menghitung sha256…"));
      const sha256 = await sha256Of(file);
      const name = file.name.toLowerCase();
      const format = name.split(".").pop() ?? "bin";
      setProgress(translate("Mengunggah berkas…"));
      const uploaded = await uploadObject(file, sha256, contentTypeOf(file.name, format));
      setProgress(translate("Mendaftarkan versi…"));
      await unwrap(
        api.POST("/v1/owner/visual-assets/{asset_id}/versions", {
          params: { path: { asset_id: asset.id } },
          body: {
            artifact_id: uploaded.artifact_id,
            sha256: uploaded.sha256,
            format,
            reason: reason.trim() || undefined,
          },
        }),
      );
      setProgress(undefined);
      setFile(undefined);
      setReason("");
      done();
    } catch (caught) {
      setError(caught as Error);
      setProgress(undefined);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="va-form"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <label className="wide">
        <span>{translate("Berkas revisi")}</span>
        <input
          id={field}
          type="file"
          accept="image/png,image/webp,image/jpeg,image/svg+xml,model/gltf-binary,model/gltf+json"
          onChange={(event) => setFile(event.target.files?.[0])}
        />
      </label>
      <label className="wide">
        <span>{translate("Alasan revisi")}</span>
        <Input
          value={reason}
          maxLength={2000}
          onChange={(event) => setReason(event.target.value)}
          placeholder={translate("mis. perbaikan kontras")}
        />
      </label>
      <div className="wide actions">
        <Button type="submit" disabled={busy || !file}>
          {busy ? translate("Mengirim…") : translate("Tambah versi")}
        </Button>
        {progress && <span role="status">{progress}</span>}
      </div>
      {error && <Failure error={error} onRetry={() => void submit()} />}
    </form>
  );
}

/** The versions of one asset, newest first, with the chosen one shown in full. */
export function VersionList({
  versions,
  chosen,
  onChoose,
}: {
  versions: NonNullable<AssetDetail["version_list"]>;
  chosen?: string;
  onChoose: (versionId: string) => void;
}) {
  return (
    <ul className="va-list">
      {versions.map((version) => (
        <li key={version.id} className="va-row">
          <strong>{translate("Versi {version}", { version: version.version })}</strong>
          <VaBadge label={versionStatusLabel(version.status)} tone={versionTone(version.status)} />
          <Code>{version.format}</Code>
          <span className="muted">{when(version.created_at)}</span>
          <span className="spacer" />
          <Button
            variant={chosen === version.id ? "default" : "outline"}
            type="button"
            onClick={() => onChoose(version.id)}
            aria-current={chosen === version.id ? "true" : undefined}
          >
            {chosen === version.id ? translate("Sedang ditampilkan") : translate("Tampilkan")}
          </Button>
        </li>
      ))}
    </ul>
  );
}
