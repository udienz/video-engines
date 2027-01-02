import { VideoDownload } from "./VideoDownload";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { size, when, wib } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { jobRef, reasonLabel, waiting } from "../labels";
import { Badge, Code, Confirm, Failure, Loaded, Pager, Panel, ReasonAction, Table } from "../parts";
import { PLATFORMS, ProtectionNotice, TargetSummary } from "./PublicationTargets";
import { PublishFields } from "./PublishFields";
import {
  effectiveAiLabel,
  newTikTokChoice,
  zernioMissing,
  planOf,
  tiktokPlanBody,
  type Edits,
  type TikTokChoice,
  type ZernioPlan,
  type ZernioTarget,
  type ZernioTargetPlanView,
} from "./publishPlan";
import { destinationsOf } from "../studioLabels";
import { ApprovalConsent, TikTokPlans } from "./TikTokPlans";
import { blocks as blockingFailure, verdict } from "./qcSeverity";

const PUBLISH_AS: Record<string, () => string> = {
  public: () => translate("Setujui & terbitkan publik"),
  unlisted: () => translate("Setujui & terbitkan tidak terdaftar"),
  private: () => translate("Setujui & terbitkan privat"),
};

type Item = Schemas["Review"];
type Destination = Schemas["DestinationOut"];

/** Ready destinations that serve the package's brand. A package without a brand has none. */
function choices(item: Item, destinations: Destination[]): Destination[] {
  const ready = (d: Destination) => d.readiness === "ready";
  if (item.brand_id != null) return destinationsOf(destinations, item.brand_id).filter(ready);
  return item.package_id == null ? destinations.filter(ready) : [];
}

function qcFailureLines(item: Item): string[] {
  const failed = item.qc.flatMap((result) => result.findings).filter(blockingFailure);
  const width = failed.find((finding) => finding.rule === "media.width");
  const height = failed.find((finding) => finding.rule === "media.height");
  const lines: string[] = [];
  if (width && height) {
    lines.push(
      translate(
        "Dimensi video terukur {width} × {height} px; diharapkan {expectedWidth} × {expectedHeight} px.",
        {
          width: String(width.actual),
          height: String(height.actual),
          expectedWidth: String(width.expected),
          expectedHeight: String(height.expected),
        },
      ),
    );
  }
  const labels: Record<string, string> = {
    "media.readable": translate("Berkas video dapat dibaca"),
    "media.video_stream": translate("Stream video tersedia"),
    "media.duration_known": translate("Durasi video tersedia"),
    "media.width": translate("Lebar video"),
    "media.height": translate("Tinggi video"),
    "media.video_codec": translate("Codec video"),
    "media.audio_codec": translate("Codec audio"),
    "media.audio_stream": translate("Stream audio tersedia"),
    "media.decodes": translate("Seluruh video dapat di-decode"),
  };
  for (const finding of failed) {
    if (width && height && (finding === width || finding === height)) continue;
    const label =
      labels[String(finding.rule)] ?? String(finding.rule ?? translate("Pemeriksaan QC"));
    const measured =
      finding.actual == null ? translate("tidak tersedia") : String(finding.actual);
    const expected = finding.expected == null ? null : String(finding.expected);
    lines.push(
      expected
        ? translate("{label}: terukur {measured}; diharapkan {expected}.", { label, measured, expected })
        : translate("{label}: terukur {measured}.", { label, measured }),
    );
  }
  return lines;
}

const EMPTY = "–";

type PublicationState = NonNullable<Schemas["Publication"]["upload_state"]>;

function uploadStatusText(state: PublicationState, errorCode?: string | null): string {
  const quota = /quota|rate|limit|usage|429/i.test(errorCode ?? "");
  switch (state) {
    case "UPLOADING":
    case "PROCESSING":
      return translate("Sedang diproses.");
    case "RETRY_WAIT":
      return quota
        ? translate("Tertunda karena kuota; sistem menunggu jadwal berikutnya, tanpa kirim ulang manual.")
        : translate("Menunggu percobaan ulang otomatis.");
    case "UNCERTAIN":
      return translate("Hasil belum pasti; kirim ulang dinonaktifkan sampai hasil dikonfirmasi.");
    case "FAILED":
      return translate("Gagal; periksa kode galat dan tindakan pemulihan.");
    case "PUBLISHED":
      return translate("Terbit.");
  }
}

/** How each TikTok target is sent, or what is missing, shown beside the target summary. */
function TargetProviderNotes({ plan }: { plan: ZernioPlan }) {
  const tiktok = plan.targets.filter((target: ZernioTarget) => target.platform === "tiktok");
  if (tiktok.length === 0) return null;
  return (
    <div className="grid gap-1" aria-label={translate("Provider tujuan")}>
      {tiktok.map((target) => {
        const missing = zernioMissing(target);
        return (
          <p
            key={target.platform + (target.destination_id ?? "")}
            className={missing ? "text-warn m-0" : "muted m-0"}
            role="status"
          >
            <strong>{translate("TikTok · {label}", { label: target.label ?? "TikTok" })}</strong>{" "}
            <span>{translate("Penyedia: {provider}", { provider: "Zernio" })}</span>
            {missing ? (
              <> · {translate("Zernio belum tersambung")}</>
            ) : target.reason_code ? (
              <>
                {" "}· <Code>{target.reason_code}</Code>
                {target.reason ? ` ${target.reason}` : ""}
                {target.consequence ? ` · ${target.consequence}` : ""}
              </>
            ) : null}
          </p>
        );
      })}
    </div>
  );
}

/** A decision that cannot be taken back is asked about first, naming what and where. */
/** Failing findings first; rules that passed stay folded, with the raw report one link away. */
function QcFindings({ item }: { item: Item }) {
  return (
    <>
      {item.qc.map((result) => {
        const failed = result.findings.filter(blockingFailure);
        const passed = result.findings.filter((finding) => !blockingFailure(finding));
        const table = (rows: typeof result.findings, caption: string) => (
          <Table
            caption={caption}
            columns={[
              translate("Aturan"),
              translate("Tingkat"),
              translate("Hasil"),
              translate("Diharapkan"),
              translate("Terukur"),
            ]}
            empty={translate("Tidak ada temuan.")}
            rows={rows.map((finding, index) => ({
              key: index,
              cells: [
                <Code>{String(finding.rule)}</Code>,
                String(finding.severity ?? "failure"),
                verdict(finding),
                String(finding.expected ?? EMPTY),
                String(finding.actual ?? EMPTY),
              ],
            }))}
          />
        );
        return (
          <div key={result.id}>
            <h3>
              {translate("{checker} versi {version}", {
                checker: result.checker,
                version: result.checker_version,
              })}
            </h3>
            {failed.length > 0 && (
              <>
                <h4>{translate("Temuan yang gagal ({count})", { count: failed.length })}</h4>
                {table(
                  failed,
                  translate("Temuan gagal {checker} untuk {title}", {
                    checker: result.checker,
                    title: item.title,
                  }),
                )}
              </>
            )}
            {passed.length > 0 && (
              <details>
                <summary>
                  {translate("{count} aturan lolos", { count: passed.length })}
                </summary>
                {table(
                  passed,
                  translate("Aturan lolos {checker} untuk {title}", {
                    checker: result.checker,
                    title: item.title,
                  }),
                )}
              </details>
            )}
            <p>
              <a href={contentUrl(result.report_artifact_id)}>{translate("Laporan lengkap")}</a>
            </p>
          </div>
        );
      })}
    </>
  );
}

export function Output({
  item,
  destinations,
  chosen,
  done,
  studioTitle,
}: {
  item: Item;
  destinations: Destination[];
  chosen: boolean;
  done: () => void;
  studioTitle?: string;
}) {
  const [destination, setDestination] = useState("");
  const [reason, setReason] = useState("");
  const [edits, setEdits] = useState<Edits>({});
  const [publishAt, setPublishAt] = useState("");
  const [tiktokChoices, setTiktokChoices] = useState<Record<string, TikTokChoice>>({});
  const [confirmed, setConfirmed] = useState(false);
  const updateDestination = (value: string) => {
    setDestination(value);
    setConfirmed(false);
  };
  const updateEdits = (next: Edits) => {
    setEdits(next);
    setConfirmed(false);
  };
  const updatePublishAt = (value: string) => {
    setPublishAt(value);
    setConfirmed(false);
  };
  const updateTiktokChoice = (id: string, next: TikTokChoice) => {
    setTiktokChoices((old) => ({ ...old, [id]: next }));
    setConfirmed(false);
  };
  const [preview, setPreview] = useState<{
    request?: unknown;
    data?: Schemas["PublicationPlan"];
    error?: Error;
  }>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const ids = useId();
  const card = useRef<HTMLDivElement>(null);
  const last = useRef<() => Promise<unknown>>(null);
  const sending = useRef(false);
  const { artifact } = item;
  const qcFailures = qcFailureLines(item);
  // The server says whether the handoff planned the targets; otherwise the owner picks one.
  const plan = useResource(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/publication-plan", { params: { query: { artifact_id: artifact.id } } })),
      [artifact.id],
    ),
    false,
  );
  const known = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []),
    false,
  );
  // A destination the owner has deleted stays in the history as its ID with this note.
  const removedNote = (id: string) =>
    known.data && !known.data.some((d) => d.id === id) ? ` (${translate("akun dibuang")})` : "";
  const planned = plan.data?.mode === "planned" ? (plan.data as ZernioPlan) : undefined;
  const tiktokTargets = useMemo(
    () =>
      (planned?.targets ?? []).filter(
        (target) =>
          target.platform === "tiktok" && target.destination_id && target.state !== "done",
      ),
    [planned],
  );
  const readyTiktok = tiktokTargets.filter(
    (target) => target.state === "ready" && (planned?.approve ?? []).includes(target.destination_id as string),
  );
  const tiktokReady = readyTiktok.length > 0;
  const previewRequest = useMemo(() => {
    if (!planned || tiktokTargets.length === 0) return null;
    const targetPlans: Record<string, ReturnType<typeof tiktokPlanBody>> = {};
    for (const target of tiktokTargets) {
      const id = target.destination_id as string;
      targetPlans[id] = tiktokPlanBody(tiktokChoices[id] ?? newTikTokChoice());
    }
    const base = planOf(edits, publishAt);
    return {
      artifact_id: artifact.id,
      overrides: base.overrides,
      publish_at: base.publish_at,
      target_plans: targetPlans,
    };
  }, [planned, tiktokTargets, tiktokChoices, edits, publishAt, artifact.id]);
  useEffect(() => {
    if (!previewRequest) return;
    let current = true;
    unwrap(api.POST("/v1/owner/publication-plan/preview", { body: previewRequest })).then(
      (data) => {
        if (current) setPreview({ request: previewRequest, data });
      },
      (caught) => {
        if (current) setPreview({ request: previewRequest, error: caught as Error });
      },
    );
    return () => {
      current = false;
    };
  }, [previewRequest]);
  // Loading is derived from whether the latest request has answered, so the effect never
  // sets state synchronously.
  const currentPreview =
    previewRequest && preview.request === previewRequest ? preview : undefined;
  const previewLoading = previewRequest !== null && currentPreview === undefined;
  const previewPlan =
    currentPreview?.data?.mode === "planned" ? (currentPreview.data as ZernioPlan) : undefined;
  const targetPlans: Record<string, ZernioTargetPlanView> =
    previewPlan?.target_plans ?? planned?.target_plans ?? {};
  const tiktokBlocking = readyTiktok.some((target) => {
    const view = targetPlans[target.destination_id as string];
    if (!previewPlan || !view?.snapshot_version) return true;
    if (view.capabilities?.supports_public === false) return true;
    return view.issues.some((issue) => !(issue as { warning?: boolean }).warning);
  });
  const approveDestinations = previewPlan?.approve ?? planned?.approve ?? [];
  const approveLabel = (() => {
    if (tiktokReady && approveDestinations.length > 0) {
      const view = readyTiktok
        .map((target) => targetPlans[target.destination_id as string])
        .find(Boolean);
      const mode = view?.mode === "public" ? translate("TikTok publik") : "";
      if (mode) {
        return translate("Setujui {count} tujuan · {mode}{time}", {
          count: approveDestinations.length,
          mode,
          time: view?.publish_at ? ` ${wib(view.publish_at)}` : "",
        });
      }
    }
    // One YouTube target that goes out now: the button itself says who will see it.
    const only = approveDestinations.length === 1 && !publishAt
      ? planned?.targets.find((target) => target.destination_id === approveDestinations[0])
      : undefined;
    const spoken = item.qc_passed ? PUBLISH_AS[only?.privacy ?? ""] : undefined;
    if (spoken) return spoken();
    return item.qc_passed
      ? translate("Setujui & terbitkan")
      : translate("Override QC dan setujui");
  })();
  // No picker or buttons until the server has said which of the two forms this is.
  const planning = !plan.data && !plan.error;
  const protection = item.protection;
  // Only the protected copy can be approved or handed off.
  const unprotected = protection != null && protection.state !== "protected";
  const options = choices(item, destinations);
  const valid = options.some((d) => d.id === destination);
  // Decisions arrive newest first, so the first one for a destination governs it.
  const governing = item.decisions.find((d) => d.destination === destination);
  const published = item.publications.some((p) => p.destination === destination);
  const destinationName = options.find((d) => d.id === destination)?.label ?? destination;
  // A plan whose QC passed is decided by one explicit click, with what it approves stated beside
  // the button. A QC override and the single-destination form keep the extra confirmation.
  const oneClick = !!planned && item.qc_passed;
  const needsConfirmation = !planning && !oneClick;
  // Why a button may be disabled: the help line, and the notes that appear with the reasons.
  const why = [
    !planned && `${ids}-help`,
    !item.qc_passed && `${ids}-closed`,
    published && `${ids}-final`,
    tiktokBlocking && `${ids}-tiktok`,
    needsConfirmation && !confirmed && `${ids}-confirm`,
    oneClick && `${ids}-consent`,
  ]
    .filter(Boolean)
    .join(" ");

  // "Tinjau QC" leads to one output; show it first.
  useEffect(() => {
    if (chosen) card.current?.scrollIntoView?.({ block: "start" });
  }, [chosen]);

  async function send(action: () => Promise<unknown>) {
    if (sending.current) return;
    sending.current = true;
    last.current = action;
    setBusy(true);
    setError(undefined);
    try {
      await action();
      plan.reload();
      done();
    } catch (caught) {
      setError(caught as Error);
      plan.reload();
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  // One decision for every planned target; the server records all of them or none. For TikTok,
  // preview first so the submitted snapshot versions are the ones the owner just saw.
  const approvePlan = (qcOverride: boolean) =>
    send(async () => {
      const form = previewPlan ?? planned;
      const views = targetPlans;
      if (tiktokReady && !previewPlan) throw new Error(translate("Lengkapi pilihan TikTok dan perbaiki temuannya sebelum menyetujui."));
      const targetPlansBody: Record<string, Schemas["TikTokTargetPlan"]> = {};
      for (const target of readyTiktok) {
        const id = target.destination_id as string;
        const choice = tiktokChoices[id] ?? newTikTokChoice();
        targetPlansBody[id] = {
          ...tiktokPlanBody({ ...choice, ai_generated: effectiveAiLabel(choice, views[id]) }),
          snapshot_version: views[id]?.snapshot_version ?? null,
        };
      }
      await unwrap(
        api.POST("/v1/owner/publication-approvals", {
          body: {
            artifact_id: artifact.id,
            sha256: form?.sha256 ?? "",
            destinations: form?.approve ?? [],
            reason: reason || null,
            qc_override: qcOverride,
            ...planOf(edits, publishAt),
            ...(readyTiktok.length > 0 ? { target_plans: targetPlansBody } : {}),
          },
        }),
      );
    });

  const rejectable = (planned?.targets ?? []).flatMap((target) =>
    target.destination_id && target.state !== "done" ? [target.destination_id] : [],
  );
  const requestRevision = () =>
    send(async () => {
      for (const target of rejectable) {
        await unwrap(
          api.POST("/v1/owner/approvals", {
            body: {
              artifact_id: artifact.id,
              destination: target,
              decision: "REJECTED",
              reason: reason || null,
              qc_override: false,
            },
          }),
        );
      }
    });

  const nothingToApprove = !planned?.approve.length || planned.missing_channels.length > 0;
  // Everything that can be decided here already was: the form keeps only the summary.
  const settled =
    nothingToApprove && !rejectable.length && !!planned?.targets.some((t) => t.state === "done");

  const decide = (decision: "APPROVED" | "REJECTED", qcOverride = false) =>
    send(() =>
      unwrap(
        api.POST("/v1/owner/approvals", {
          body: {
            artifact_id: artifact.id,
            destination,
            decision,
            reason: reason || null,
            qc_override: qcOverride,
          },
        }),
      ),
    );

  const handOff = () =>
    send(() =>
      unwrap(
        api.POST("/v1/owner/publications", {
          body: {
            artifact_id: artifact.id,
            destination,
            approve: false,
            ...planOf(edits, publishAt),
          },
        }),
      ),
    );

  // One click from a passed QC to a queued upload; the server records both or neither.
  const approveAndHandOff = () =>
    send(() =>
      unwrap(
        api.POST("/v1/owner/publications", {
          body: {
            artifact_id: artifact.id,
            destination,
            approve: true,
            reason: reason || null,
            ...planOf(edits, publishAt),
          },
        }),
      ),
    );

  return (
    <div ref={card}>
      <Panel
        icon="shield"
        title={studioTitle ?? item.title}
        note={`${
          studioTitle && studioTitle !== item.title ? `${item.title} · ` : ""
        }${jobRef({ package_id: item.package_id, id: item.workflow_instance_id })}${
          item.package_revision ? ` r${item.package_revision}` : ""
        }`}
        link={{ href: `#/jobs/${item.workflow_instance_id}`, label: translate("Lihat job") }}
      >
        <p>
          <span className={`badge ${item.qc_passed ? "good" : "bad"}`}>
            {item.qc_passed ? translate("QC lolos") : translate("QC gagal")}
          </span>{" "}
          {artifact.artifact_type}, {size(artifact.size_bytes)}, SHA-256{" "}
          <code title={artifact.sha256 ?? ""} translate="no">
            {artifact.sha256?.slice(0, 16)}
          </code>
        </p>
        {!item.qc_passed && (
          <section className="failure" aria-labelledby={`${ids}-qc-error`}>
            <h3 id={`${ids}-qc-error`}>{translate("QC gagal: perlu koreksi")}</h3>
            <p>{translate("Video belum bisa diserahkan ke publikasi. Temuan yang gagal:")}</p>
            {qcFailures.length ? (
              <ul>
                {qcFailures.map((failure) => <li key={failure}>{failure}</li>)}
              </ul>
            ) : (
              <p>
                {translate(
                  "Laporan memberi verdict gagal tanpa rincian temuan. Buka laporan QC lengkap di bawah.",
                )}
              </p>
            )}
            {item.studio_video_id ? (
              <p>
                <a href={`#/studio/${encodeURIComponent(item.studio_video_id)}?tab=naskah`}>
                  {translate("Buka koreksi di Studio")}
                </a>
              </p>
            ) : (
              <p>
                {translate(
                  "Artifact ini tidak punya Video di Studio. Perbaiki dengan membuat Video baru di Studio.",
                )}
              </p>
            )}
          </section>
        )}
        {protection && (
          <ProtectionNotice
            protection={protection}
            jobId={item.workflow_instance_id}
            published={item.publications.length > 0}
            done={done}
          />
        )}
        {artifact.media_type?.startsWith("video/") && (
          <video controls preload="metadata" src={contentUrl(artifact.id)} aria-label={item.title} />
        )}
        <div className="actions">
          <VideoDownload {...artifact} title={studioTitle ?? item.title} />
          <a href={contentUrl(artifact.id)}>
            {translate("Buka berkas")} <span className="visually-hidden">{item.title}</span>
          </a>
        </div>
        <QcFindings item={item} />
        {item.borrowed_pictures && (
          <p role="note">
            <span className="badge warn">
              {item.borrowed_pictures.look_first
                ? translate("Perlu dilihat sebelum terbit")
                : translate("Ada gambar pinjaman")}
            </span>{" "}
            {translate("{count} dari {total} adegan memakai gambar adegan terdekat karena gambarnya sendiri tidak ada: {scenes}.", {
              count: item.borrowed_pictures.scene_ids.length,
              total: item.borrowed_pictures.total,
              scenes: item.borrowed_pictures.scene_ids.join(", "),
            })}{" "}
            {item.studio_video_id && (
              <a href={`#/studio/${encodeURIComponent(item.studio_video_id)}?tab=scene`}>
                {translate("Ganti gambarnya di Studio")}
              </a>
            )}
          </p>
        )}
        {((item.credits ?? []).length > 0 || item.credits_error) && (
          <>
            <h3>{translate("Kredit footage")}</h3>
            {item.credits_error ? (
              <p role="alert">
                {translate("Kredit tidak bisa dibaca dari bundel")} (<Code>{item.credits_error}</Code>).{" "}
                {translate("Unggahan akan gagal sampai ini beres.")}
              </p>
            ) : null}
            <Table
              caption={translate("Kredit footage untuk {title}", { title: item.title })}
              columns={[translate("Penyedia"), translate("Fotografer"), translate("Lisensi"), translate("Sumber")]}
              empty={translate("Tidak ada kredit.")}
              rows={(item.credits ?? []).map((c, index) => ({
                key: index,
                cells: [
                  c.provider,
                  c.author,
                  c.license,
                  c.source_url.startsWith("https://") ? (
                    <a href={c.source_url} rel="noopener noreferrer">
                      {translate("Halaman foto")}
                    </a>
                  ) : (
                    EMPTY
                  ),
                ],
              }))}
            />
          </>
        )}
        <h3>{translate("Keputusan dan penyerahan")}</h3>
        <Table
          caption={translate("Keputusan untuk {title}", { title: item.title })}
          columns={[
            translate("Tujuan"),
            translate("Keputusan"),
            translate("Oleh"),
            translate("Alasan"),
            translate("Waktu"),
          ]}
          empty={translate("Belum ada keputusan.")}
          rows={item.decisions.map((d) => ({
            key: d.id,
            cells: [
              d.destination,
              <>
                <Badge value={d.decision} /> {d.qc_override && <Badge value="QC override" />}
              </>,
              d.decided_by,
              d.reason ?? EMPTY,
              when(d.created_at),
            ],
          }))}
        />
        {item.publications.map((p) => (
          <div key={p.id}>
            <p>
              {translate("Diserahkan ke")} <strong>{p.destination}</strong>{removedNote(p.destination)}{" "}
              {translate("pada {time}.", { time: when(p.created_at) })}{" "}
              {p.upload_state ? (
                <>
                  <Badge value={p.upload_state} />{" "}
                  <span>{uploadStatusText(p.upload_state, p.error_code)}</span>
                </>
              ) : (
                <span className="muted">{translate("Belum ada adapter yang mengunggahnya.")}</span>
              )}{" "}
              {p.publish_at && (
                <>{translate("Tayang terjadwal {time}.", { time: when(p.publish_at) })} </>
              )}
              {p.thumbnail_state && (
                <>
                  {translate("Thumbnail:")} <Badge value={p.thumbnail_state} />{" "}
                </>
              )}
              {p.playlist_state && (
                <>
                  {translate("Playlist:")} <Badge value={p.playlist_state} />{" "}
                </>
              )}
              {p.remote_url && (
                <a href={p.remote_url}>
                  {translate("Buka video")}{" "}
                  <span className="visually-hidden">
                    {translate("di {destination}", { destination: p.destination })}
                  </span>
                </a>
              )}
            </p>
            {p.playlist_state === "FAILED" && (
              <p className="failure" role="alert">
                {reasonLabel(p.playlist_error)} <Code>{p.playlist_error}</Code>{" "}
                {translate("Tambahkan video ke playlist lewat YouTube Studio.")}
              </p>
            )}
            {(p.error_code || p.thumbnail_error) && (
              <p className="failure" role="alert">
                {reasonLabel(p.error_code ?? p.thumbnail_error)}{" "}
                <Code>{p.error_code ?? p.thumbnail_error}</Code>
              </p>
            )}
            {p.thumbnail_state === "FAILED" && (
              <ReasonAction
                label={translate("Ulangi thumbnail")}
                subject={p.destination}
                required={false}
                run={(reason) =>
                  unwrap(
                    api.POST("/v1/owner/publications/{publication_id}/thumbnail/retry", {
                      params: { path: { publication_id: p.id } },
                      body: { reason },
                    }),
                  )
                }
                done={done}
              />
            )}
            {p.upload_state === "UNCERTAIN" && (
              <>
                <p className="muted">
                  {translate(
                    "Upload terputus saat video sedang dikirim, jadi video mungkin sudah ada di kanal. Periksa kanal, lalu catat yang Anda temukan. Upload baru menunggu catatan ini.",
                  )}
                </p>
                <p className="muted m-0">
                  {translate("Kirim ulang dinonaktifkan selama hasil belum pasti.")}
                </p>
                <ReasonAction
                  label={translate("Tidak ada di kanal")}
                  subject={p.destination}
                  required={false}
                  run={(reason) =>
                    unwrap(
                      api.POST("/v1/owner/publications/{publication_id}/resolve", {
                        params: { path: { publication_id: p.id } },
                        body: { reason, uploaded: false },
                      }),
                    )
                  }
                  done={done}
                />{" "}
                <ReasonAction
                  label={translate("Sudah ada di kanal")}
                  subject={p.destination}
                  required={false}
                  detail={{
                    label: translate("ID video di {destination}", { destination: p.destination }),
                    pattern: "[A-Za-z0-9_\\-]+",
                    title: translate("ID dari alamat video, misalnya dQw4w9WgXcQ (YouTube) atau kode Reel (Instagram)"),
                  }}
                  run={(reason, remoteId) =>
                    unwrap(
                      api.POST("/v1/owner/publications/{publication_id}/resolve", {
                        params: { path: { publication_id: p.id } },
                        body: { reason, uploaded: true, remote_id: remoteId },
                      }),
                    )
                  }
                  done={done}
                />
              </>
            )}
            {p.upload_state === "FAILED" && (
              <ReasonAction
                label={translate("Ulangi upload")}
                subject={p.destination}
                required={false}
                run={(reason) =>
                  unwrap(
                    api.POST("/v1/owner/publications/{publication_id}/retry", {
                      params: { path: { publication_id: p.id } },
                      body: { reason },
                    }),
                  )
                }
                done={done}
              />
            )}
          </div>
        ))}
        <form className="decision" onSubmit={(e) => e.preventDefault()}>
          {planning ? (
            <p className="muted m-0" role="status">{translate("Memuat rencana publikasi…")}</p>
          ) : planned ? (
            <>
              <TargetSummary plan={planned} />
              <TargetProviderNotes plan={planned} />
            </>
          ) : (
            <>
            <label htmlFor={`${ids}-destination`}>{translate("Tujuan publikasi")}</label>
            <NativeSelect
              id={`${ids}-destination`}
              value={destination}
              aria-describedby={`${ids}-help`}
              onChange={(e) => updateDestination(e.target.value)}
            >
              <option value="">{translate("Pilih tujuan…")}</option>
              {options.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.label} ({PLATFORMS[d.platform] ?? d.platform})
                </option>
              ))}
            </NativeSelect>
            <p id={`${ids}-help`} className="muted">
              {item.brand_id != null && translate("Brand paket: {brand}.", { brand: item.brand_id })}{" "}
              {item.brand_id == null && item.package_id != null && (
                <strong>
                  {translate("Paket ini tidak menyebut brand, jadi belum punya tujuan publikasi.")}{" "}
                </strong>
              )}
              {translate("Hanya tujuan yang aktif dan punya kredensial yang tampil. Satu keputusan untuk satu tujuan.")}
              {options.length === 0 &&
                item.package_id == null &&
                ` ${translate("Tambahkan tujuan di Pengaturan.")}`}
            </p>
            </>
          )}
          {!settled && (
            <>
              <label htmlFor={`${ids}-reason`}>
                {item.qc_passed
                  ? translate("Alasan (opsional)")
                  : translate("Alasan (wajib untuk override QC)")}
              </label>
              <Input
                id={`${ids}-reason`}
                name="reason"
                autoComplete="off"
                value={reason}
                maxLength={2000}
                onChange={(e) => setReason(e.target.value)}
              />
              {planned && tiktokTargets.length > 0 && (
                <TikTokPlans
                  targets={planned.targets}
                  choices={tiktokChoices}
                  views={targetPlans}
                  loading={previewLoading}
                  error={currentPreview?.error}
                  onChange={updateTiktokChoice}
                />
              )}
              <PublishFields
                platforms={
                  planned
                    ? planned.targets.map((t) => t.platform)
                    : options.filter((d) => d.id === destination).map((d) => d.platform)
                }
                metadata={item.publish_metadata}
                hasThumbnail={item.has_thumbnail}
                edits={edits}
                setEdits={updateEdits}
                publishAt={publishAt}
                setPublishAt={updatePublishAt}
              />
              {needsConfirmation && <div className="field">
                <label className="flex min-h-11 items-start gap-2" htmlFor={`${ids}-confirm`}>
                  <input
                    id={`${ids}-confirm`}
                    type="checkbox"
                    checked={confirmed}
                    onChange={(e) => setConfirmed(e.target.checked)}
                  />
                  <span>
                    {translate(
                      "Saya sudah memeriksa video final, caption dan kredit, sampul, zona waktu, audiens, interaksi, label AI, dan deklarasi komersial.",
                    )}
                  </span>
                </label>
                <span className="muted">
                  {translate(
                    "Konfirmasi ini tidak aktif secara bawaan dan dihapus setiap kali materi berubah.",
                  )}
                </span>
              </div>}
              {!item.qc_passed && (
                <p id={`${ids}-closed`}>{translate("Persetujuan biasa ditutup karena QC gagal.")}</p>
              )}
              {tiktokReady && tiktokBlocking && (
                <p id={`${ids}-tiktok`}>
                  {translate("Lengkapi pilihan TikTok dan perbaiki temuannya sebelum menyetujui.")}
                </p>
              )}
              {oneClick && !nothingToApprove && (
                <ApprovalConsent
                  id={`${ids}-consent`}
                  targets={(planned?.targets ?? []).filter((target) =>
                    approveDestinations.includes(target.destination_id ?? ""),
                  )}
                  views={targetPlans}
                  publishAt={publishAt}
                />
              )}
              {planning ? null : planned ? (
                <div className="actions">
                  {oneClick ? (
                    <Button
                      aria-label={
                        tiktokReady
                          ? undefined
                          : `${approveLabel} ${item.title}`
                      }
                      aria-describedby={why || undefined}
                      disabled={
                        busy || unprotected || nothingToApprove || tiktokBlocking || previewLoading
                      }
                      onClick={() => void approvePlan(false)}
                    >
                      {approveLabel}
                    </Button>
                  ) : (
                  <Confirm
                    title={translate("Setujui & terbitkan “{title}”?", { title: item.title })}
                    label={translate("Setujui & terbitkan")}
                    onConfirm={() => void approvePlan(true)}
                    trigger={
                      <Button
                        aria-label={
                          tiktokReady
                            ? undefined
                            : translate("Setujui & terbitkan {title}", { title: item.title })
                        }
                        aria-describedby={why || undefined}
                        disabled={
                          busy ||
                          unprotected ||
                          nothingToApprove ||
                          tiktokBlocking ||
                          previewLoading ||
                          !confirmed ||
                          !reason.trim()
                        }
                      >
                        {approveLabel}
                      </Button>
                    }
                  >
                    {translate("Anda menyetujui berkas ini untuk semua tujuan di rencana. Keputusan ini final.")}
                    {` ${translate("QC gagal dengan temuan: {failures}", { failures: qcFailures.join(" ") })}`}
                  </Confirm>
                  )}
                  <Confirm
                    title={translate("Minta revisi “{title}”?", { title: item.title })}
                    label={translate("Minta revisi")}
                    destructive
                    onConfirm={() => void requestRevision()}
                    trigger={
                      <Button
                        variant="outline"
                        aria-label={translate("Minta revisi {title}", { title: item.title })}
                        disabled={busy || rejectable.length === 0}
                      >
                        {translate("Minta revisi")}
                      </Button>
                    }
                  >
                    {translate("Berkas ini ditolak untuk semua tujuan di rencana. Keputusan ini final.")}
                  </Confirm>
                </div>
              ) : (
                <div className="actions">
                  <Confirm
                    title={translate("Setujui untuk {destination}?", { destination: destinationName })}
                    label={translate("Setujui")}
                    onConfirm={() => void decide("APPROVED")}
                    trigger={
                      <Button
                        aria-label={translate("Setujui {title}", { title: item.title })}
                        aria-describedby={why}
                        disabled={busy || unprotected || !valid || published || !item.qc_passed || !confirmed}
                      >
                        {translate("Setujui")}
                      </Button>
                    }
                  >
                    {translate("Anda menyetujui “{title}” untuk {destination}. Keputusan ini final.", {
                      title: item.title,
                      destination: destinationName,
                    })}
                  </Confirm>
                  {!item.qc_passed && (
                    <Confirm
                      title={translate("Setujui {title} dengan override QC?", { title: item.title })}
                      label={translate("Override QC dan setujui")}
                      onConfirm={() => void decide("APPROVED", true)}
                      trigger={
                        <Button
                          variant="outline"
                          aria-label={translate("Override QC dan setujui {title}", { title: item.title })}
                          aria-describedby={`${ids}-closed`}
                          disabled={busy || unprotected || !valid || published || !reason.trim() || !confirmed}
                        >
                          {translate("Override QC dan setujui")}
                        </Button>
                      }
                    >
                      {translate(
                        "QC gagal dengan temuan: {failures} Alasan override Anda akan dicatat bersama artifact dan hasil QC yang ditinjau. Pastikan koreksi memang tidak diperlukan sebelum melanjutkan.",
                        { failures: qcFailures.join(" ") },
                      )}
                    </Confirm>
                  )}
                  <Confirm
                    title={translate("Tolak untuk {destination}?", { destination: destinationName })}
                    label={translate("Tolak")}
                    destructive
                    onConfirm={() => void decide("REJECTED")}
                    trigger={
                      <Button
                        variant="outline"
                        aria-label={translate("Tolak {title}", { title: item.title })}
                        aria-describedby={why}
                        disabled={busy || !valid || published}
                      >
                        {translate("Tolak")}
                      </Button>
                    }
                  >
                    {translate("Anda menolak “{title}” untuk {destination}. Keputusan ini final.", {
                      title: item.title,
                      destination: destinationName,
                    })}
                  </Confirm>
                  {!published && governing?.decision !== "APPROVED" && item.qc_passed && (
                    <Confirm
                      title={translate("Setujui & serahkan “{title}” ke {destination}?", {
                        title: item.title,
                        destination: destinationName,
                      })}
                      label={translate("Setujui & serahkan")}
                      onConfirm={() => void approveAndHandOff()}
                      trigger={
                        <Button
                          aria-label={translate("Setujui & serahkan {title}", { title: item.title })}
                          aria-describedby={why}
                          disabled={busy || unprotected || !valid || published || !confirmed}
                        >
                          {translate("Setujui & serahkan")}
                        </Button>
                      }
                    >
                      {translate(
                        "Anda menyetujui “{title}” untuk {destination} lalu menyerahkannya untuk diunggah. Keputusan ini final.",
                        { title: item.title, destination: destinationName },
                      )}
                    </Confirm>
                  )}
                  <Confirm
                    title={translate("Serahkan ke publikasi di {destination}?", {
                      destination: destinationName,
                    })}
                    label={translate("Serahkan")}
                    onConfirm={() => void handOff()}
                    trigger={
                      <Button
                        variant="outline"
                        aria-label={translate("Serahkan {title} ke publikasi", { title: item.title })}
                        aria-describedby={why}
                        disabled={busy || unprotected || !valid || published || !confirmed || governing?.decision !== "APPROVED"}
                      >
                        {translate("Serahkan ke publikasi")}
                      </Button>
                    }
                  >
                    {translate(
                      "“{title}” akan diserahkan ke {destination} untuk diunggah. Penyerahan ini final.",
                      { title: item.title, destination: destinationName },
                    )}
                  </Confirm>
                </div>
              )}
              <p role="status" aria-live="polite" className="empty:mb-0">
                {busy ? translate("Mengirim…") : ""}
              </p>
              {published && (
                <p id={`${ids}-final`}>
                  {translate("Sudah diserahkan ke tujuan ini; keputusannya final.")}
                </p>
              )}
              {error && <Failure error={error} onRetry={() => last.current && void send(last.current)} />}
            </>
          )}
        </form>
      </Panel>
    </div>
  );
}

/**
 * Studio outputs that wait for the owner, listed where the QC menu would otherwise look empty: the
 * counter on Ringkasan and this page must agree.
 */
function StudioWaiting() {
  const waiting = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 20, studio: true } } })),
      [],
    ),
    false,
  );
  const items = waiting.data?.items ?? [];
  if (items.length === 0) return null;
  return (
    <div className="panel" role="note">
      <p className="m-0">
        <strong>
          {translate(
            "{count} output Video Studio menunggu keputusan Anda di tab Terbitkan masing-masing:",
            { count: items.length },
          )}
        </strong>
      </p>
      <ul>
        {items.map((item) => (
          <li key={item.artifact.id}>
            <a href={`#/studio/${encodeURIComponent(item.studio_video_id ?? "")}?tab=terbit`}>{item.title}</a>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The outputs to review. `videoId` keeps one Video's (the Studio Terbit tab); `studio` keeps only
 * Studio-owned (true) or only other (false) Videos. An output of a Studio Video opened here by its
 * ID moves to that Video's Terbit tab, where the Studio's outputs are decided.
 */
export function Review({
  chosen,
  videoId,
  studio,
  studioTitle,
}: {
  chosen?: string;
  videoId?: string;
  studio?: boolean;
  studioTitle?: string;
}) {
  const [query, setQuery] = useHashQuery();
  const before = query.get("before") ?? undefined;
  const picked = query.get("hasil") ?? chosen;
  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/reviews", { params: { query: { limit: 10, before, video_id: videoId, studio } } }),
        ),
      [before, videoId, studio],
    ),
    // A page being decided on should not move under the owner.
    false,
  );

  useEffect(() => {
    if (!chosen || videoId) return;
    let current = true;
    unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 1, artifact_id: chosen } } })).then(
      (page) => {
        const owner = page.items[0]?.studio_video_id;
        if (current && owner) window.location.replace(`#/studio/${encodeURIComponent(owner)}?tab=terbit`);
      },
      () => undefined, // the list below shows the failure
    );
    return () => {
      current = false;
    };
  }, [chosen, videoId]);

  const destinations = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/destinations")), []),
    false,
  );

  // Reloading says so in words; the live region stays on the page so the text change is heard.
  const [asked, setAsked] = useState<{ data: unknown; before?: string }>();
  const reloading = asked?.before === before && !list.error;
  const reloadNote = !reloading
    ? ""
    : list.data !== asked?.data
      ? translate("Antrean dimuat ulang.")
      : translate("Memuat ulang…");

  return (
    <>
      <p>
        <Button
          variant="outline"
          type="button"
          onClick={() => {
            setAsked({ data: list.data, before });
            list.reload();
          }}
        >
          {translate("Muat ulang")}
        </Button>
      </p>
      <p role="status" aria-live="polite" className="muted empty:mb-0">
        {reloadNote}
      </p>
      <Loaded resource={list} what={translate("antrean review")}>
        {(page) => (
          <>
            {page.items.length === 0 && (
              <p className="empty">
                {videoId
                  ? translate(
                      "Belum ada hasil render untuk Video ini. Hasilnya muncul di sini setelah video dirender dan diperiksa QC.",
                    )
                  : translate(
                      "Belum ada yang perlu ditinjau. Output muncul di sini setelah produksinya selesai dan diperiksa QC.",
                    )}
                {studio === false &&
                  ` ${translate("Output Video Studio ditinjau di tab Terbitkan halaman Studio-nya.")}`}
              </p>
            )}
            {studio === false && <StudioWaiting />}
            {(() => {
              // One item opens straight away; a queue shows its list first, then one detail (F07).
              const open = picked
                ? page.items.find((item) => item.artifact.id === picked)
                : page.items.length === 1
                  ? page.items[0]
                  : undefined;
              if (!open) {
                return (
                  <Table
                    paged={false}
                    caption={translate("Output yang perlu ditinjau")}
                    columns={[
                      translate("Judul"),
                      translate("Paket"),
                      translate("QC"),
                      translate("Status"),
                    ]}
                    empty={translate("Belum ada yang perlu ditinjau.")}
                    rows={page.items.map((item) => ({
                      key: item.artifact.id,
                      cells: [
                        <a
                          href={`#${window.location.hash.split("?")[0].slice(1)}?${new URLSearchParams({ ...Object.fromEntries(query), hasil: item.artifact.id })}`}
                          onClick={(event) => {
                            event.preventDefault();
                            setQuery({ hasil: item.artifact.id });
                          }}
                        >
                          {studioTitle ?? item.title}
                        </a>,
                        studioTitle && studioTitle !== item.title ? (
                          <span>
                            {item.title}
                            <small className="block muted">
                              {jobRef({ package_id: item.package_id, id: item.workflow_instance_id })}
                            </small>
                          </span>
                        ) : (
                          jobRef({ package_id: item.package_id, id: item.workflow_instance_id })
                        ),
                        item.qc_passed ? translate("QC lolos") : translate("QC gagal"),
                        item.publications.length > 0
                          ? translate("Sudah diserahkan")
                          : waiting(item)
                            ? translate("Menunggu keputusan")
                            : translate("Sudah diputuskan"),
                      ],
                    }))}
                  />
                );
              }
              return (
                <>
                  {page.items.length > 1 && (
                    <p>
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => setQuery({ hasil: undefined })}
                      >
                        {translate("Kembali ke daftar")}
                      </Button>
                    </p>
                  )}
                  <Output
                    key={open.artifact.id}
                    item={open}
                    destinations={destinations.data ?? []}
                    chosen={open.artifact.id === chosen}
                    done={list.reload}
                    studioTitle={studioTitle}
                  />
                </>
              );
            })()}
            <Pager cursor={before} next={page.next} onChange={(cursor) => setQuery({ before: cursor })} />
          </>
        )}
      </Loaded>
    </>
  );
}
