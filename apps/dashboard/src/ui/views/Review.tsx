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
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { jobRef, reasonLabel } from "../labels";
import { Badge, Code, Failure, Loaded, Pager, Panel, ReasonAction, Table } from "../parts";
import { PublishFields } from "./PublishFields";
import { planOf, type Edits } from "./publishPlan";
import { blocks as blockingFailure, verdict } from "./qcSeverity";

type Item = Schemas["Review"];
type Destination = Schemas["DestinationOut"];

const PLATFORMS: Record<string, string> = {
  youtube: "YouTube",
  instagram: "Instagram Reels",
  tiktok: "TikTok",
};

/** Ready destinations that serve the package's brand. A package without a brand has none. */
function choices(item: Item, destinations: Destination[]): Destination[] {
  const ready = destinations.filter((d) => d.readiness === "ready");
  if (item.brand_id != null) return ready.filter((d) => d.brand_id === item.brand_id);
  return item.package_id == null ? ready : [];
}

function qcFailureLines(item: Item): string[] {
  const failed = item.qc.flatMap((result) => result.findings).filter(blockingFailure);
  const width = failed.find((finding) => finding.rule === "media.width");
  const height = failed.find((finding) => finding.rule === "media.height");
  const lines: string[] = [];
  if (width && height) {
    lines.push(
      `Dimensi video terukur ${String(width.actual)} × ${String(height.actual)} px; ` +
        `diharapkan ${String(width.expected)} × ${String(height.expected)} px.`,
    );
  }
  const labels: Record<string, string> = {
    "media.readable": "Berkas video dapat dibaca",
    "media.video_stream": "Stream video tersedia",
    "media.duration_known": "Durasi video tersedia",
    "media.width": "Lebar video",
    "media.height": "Tinggi video",
    "media.video_codec": "Codec video",
    "media.audio_codec": "Codec audio",
    "media.audio_stream": "Stream audio tersedia",
    "media.decodes": "Seluruh video dapat di-decode",
  };
  for (const finding of failed) {
    if (width && height && (finding === width || finding === height)) continue;
    const label = labels[String(finding.rule)] ?? String(finding.rule ?? "Pemeriksaan QC");
    const measured = finding.actual == null ? "tidak tersedia" : String(finding.actual);
    const expected = finding.expected == null ? null : String(finding.expected);
    lines.push(`${label}: terukur ${measured}${expected ? `; diharapkan ${expected}` : ""}.`);
  }
  return lines;
}

function correctionIssueUrl(item: Item, failures: string[]): string {
  const title = `Koreksi QC ${item.package_id} r${item.package_revision ?? "?"}`;
  const body = [
    "Video Engines menemukan kegagalan QC pada hasil produksi ini.",
    "",
    `Package: ${item.package_id}`,
    `Package revision: ${item.package_revision ?? "unknown"}`,
    `Artifact: ${item.artifact.id}`,
    `Workflow: ${item.workflow_instance_id}`,
    "",
    "Temuan QC:",
    ...failures.map((failure) => `- ${failure}`),
    "",
    "Mohon koreksi sumber video dan kirim package revision baru melalui Editorial Intake. " +
      "Artifact dan hasil QC lama tetap menjadi riwayat.",
  ].join("\n");
  const query = new URLSearchParams({ title, body });
  return `https://github.com/udienz/video-editorial/issues/new?${query}`;
}

const EMPTY = "–";

/** A decision that cannot be taken back is asked about first, naming what and where. */
function Confirm({
  trigger,
  title,
  label,
  destructive = false,
  onConfirm,
  children,
}: {
  trigger: ReactNode;
  title: string;
  label: string;
  destructive?: boolean;
  onConfirm: () => void;
  children: ReactNode;
}) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{children}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="min-h-11">Batal</AlertDialogCancel>
          <AlertDialogAction variant={destructive ? "destructive" : "default"} onClick={onConfirm}>
            {label}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function Output({
  item,
  destinations,
  chosen,
  done,
}: {
  item: Item;
  destinations: Destination[];
  chosen: boolean;
  done: () => void;
}) {
  const [destination, setDestination] = useState("");
  const [reason, setReason] = useState("");
  const [edits, setEdits] = useState<Edits>({});
  const [publishAt, setPublishAt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const ids = useId();
  const card = useRef<HTMLDivElement>(null);
  const last = useRef<() => Promise<unknown>>(null);
  const { artifact } = item;
  const qcFailures = qcFailureLines(item);
  const options = choices(item, destinations);
  const valid = options.some((d) => d.id === destination);
  // Decisions arrive newest first, so the first one for a destination governs it.
  const governing = item.decisions.find((d) => d.destination === destination);
  const published = item.publications.some((p) => p.destination === destination);
  const destinationName = options.find((d) => d.id === destination)?.label ?? destination;
  // Why a button may be disabled: the help line, and the notes that appear with the reasons.
  const why = [`${ids}-help`, !item.qc_passed && `${ids}-closed`, published && `${ids}-final`]
    .filter(Boolean)
    .join(" ");

  // "Tinjau QC" leads to one output; show it first.
  useEffect(() => {
    if (chosen) card.current?.scrollIntoView?.({ block: "start" });
  }, [chosen]);

  async function send(action: () => Promise<unknown>) {
    last.current = action;
    setBusy(true);
    setError(undefined);
    try {
      await action();
      done();
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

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

  return (
    <div ref={card}>
      <Panel
        icon="shield"
        title={item.title}
        note={`${jobRef({ package_id: item.package_id, id: item.workflow_instance_id })}${
          item.package_revision ? ` r${item.package_revision}` : ""
        }`}
        link={{ href: `#/jobs/${item.workflow_instance_id}`, label: "Lihat job" }}
      >
        <p>
          <span className={`badge ${item.qc_passed ? "good" : "bad"}`}>
            {item.qc_passed ? "QC lolos" : "QC gagal"}
          </span>{" "}
          {artifact.artifact_type}, {size(artifact.size_bytes)}, SHA-256{" "}
          <code title={artifact.sha256 ?? ""} translate="no">
            {artifact.sha256?.slice(0, 16)}
          </code>
        </p>
        {!item.qc_passed && (
          <section className="failure" aria-labelledby={`${ids}-qc-error`}>
            <h3 id={`${ids}-qc-error`}>QC gagal: perlu koreksi</h3>
            <p>Video belum bisa diserahkan ke publikasi. Temuan yang gagal:</p>
            {qcFailures.length ? (
              <ul>
                {qcFailures.map((failure) => <li key={failure}>{failure}</li>)}
              </ul>
            ) : (
              <p>
                Laporan memberi verdict gagal tanpa rincian temuan. Buka laporan QC lengkap di bawah.
              </p>
            )}
            {item.studio_video_id ? (
              <p>
                <a href={`#/studio/${encodeURIComponent(item.studio_video_id)}?tab=naskah`}>
                  Buka koreksi di Studio
                </a>
              </p>
            ) : item.package_id ? (
              <p>
                <a
                  href={`https://github.com/udienz/video-editorial/tree/main/videos/${encodeURIComponent(item.package_id)}`}
                  rel="noreferrer noopener"
                  target="_blank"
                >
                  Buka sumber Editorial
                </a>{" "}
                <a
                  href={correctionIssueUrl(item, qcFailures)}
                  rel="noreferrer noopener"
                  target="_blank"
                >
                  Buat permintaan koreksi dengan rincian QC
                </a>
              </p>
            ) : (
              <p>
                Sumber koreksi tidak tercatat untuk artifact ini. Gunakan ID artifact saat meminta bantuan.
              </p>
            )}
          </section>
        )}
        {artifact.media_type?.startsWith("video/") && (
          <video controls preload="metadata" src={contentUrl(artifact.id)} aria-label={item.title} />
        )}
        <p>
          <a href={contentUrl(artifact.id)}>
            Buka berkas <span className="visually-hidden">{item.title}</span>
          </a>
        </p>
        {item.qc.map((result) => (
          <div key={result.id}>
            <h3>
              {result.checker} versi {result.checker_version}
            </h3>
            <Table
              caption={`Temuan ${result.checker} untuk ${item.title}`}
              columns={["Aturan", "Tingkat", "Hasil", "Diharapkan", "Terukur"]}
              empty="Tidak ada temuan."
              rows={result.findings.map((finding, index) => ({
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
            <p>
              <a href={contentUrl(result.report_artifact_id)}>Laporan lengkap</a>
            </p>
          </div>
        ))}
        {((item.credits ?? []).length > 0 || item.credits_error) && (
          <>
            <h3>Kredit footage</h3>
            {item.credits_error ? (
              <p role="alert">
                Kredit tidak bisa dibaca dari bundel (<Code>{item.credits_error}</Code>). Unggahan
                ke YouTube akan gagal sampai ini beres.
              </p>
            ) : null}
            <Table
              caption={`Kredit footage untuk ${item.title}`}
              columns={["Penyedia", "Fotografer", "Lisensi", "Sumber"]}
              empty="Tidak ada kredit."
              rows={(item.credits ?? []).map((c, index) => ({
                key: index,
                cells: [
                  c.provider,
                  c.author,
                  c.license,
                  c.source_url.startsWith("https://") ? (
                    <a href={c.source_url} rel="noopener noreferrer">
                      Halaman foto
                    </a>
                  ) : (
                    EMPTY
                  ),
                ],
              }))}
            />
          </>
        )}
        <h3>Keputusan dan penyerahan</h3>
        <Table
          caption={`Keputusan untuk ${item.title}`}
          columns={["Tujuan", "Keputusan", "Oleh", "Alasan", "Waktu"]}
          empty="Belum ada keputusan."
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
              Diserahkan ke <strong>{p.destination}</strong> pada {when(p.created_at)}.{" "}
              {p.upload_state ? (
                <Badge value={p.upload_state} />
              ) : (
                <span className="muted">Belum ada adapter yang mengunggahnya.</span>
              )}{" "}
              {p.publish_at && <>Tayang terjadwal {when(p.publish_at)}. </>}
              {p.thumbnail_state && (
                <>
                  Thumbnail: <Badge value={p.thumbnail_state} />{" "}
                </>
              )}
              {p.remote_url && (
                <a href={p.remote_url}>
                  Buka video <span className="visually-hidden">di {p.destination}</span>
                </a>
              )}
            </p>
            {(p.error_code || p.thumbnail_error) && (
              <p className="failure" role="alert">
                {reasonLabel(p.error_code ?? p.thumbnail_error)}{" "}
                <Code>{p.error_code ?? p.thumbnail_error}</Code>
              </p>
            )}
            {p.thumbnail_state === "FAILED" && (
              <ReasonAction
                label="Ulangi thumbnail"
                subject={p.destination}
                required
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
                  Upload terputus saat video sedang dikirim, jadi video mungkin sudah ada di kanal.
                  Periksa kanal, lalu catat yang Anda temukan. Upload baru menunggu catatan ini.
                </p>
                <ReasonAction
                  label="Tidak ada di kanal"
                  subject={p.destination}
                  required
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
                  label="Sudah ada di kanal"
                  subject={p.destination}
                  required
                  detail={{
                    label: `ID video di ${p.destination}`,
                    pattern: "[A-Za-z0-9_\\-]+",
                    title: "ID video dari alamatnya, misalnya dQw4w9WgXcQ",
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
                label="Ulangi upload"
                subject={p.destination}
                required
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
          <label htmlFor={`${ids}-destination`}>Tujuan publikasi</label>
          <NativeSelect
            id={`${ids}-destination`}
            value={destination}
            aria-describedby={`${ids}-help`}
            onChange={(e) => setDestination(e.target.value)}
          >
            <option value="">Pilih tujuan…</option>
            {options.map((d) => (
              <option key={d.id} value={d.id}>
                {d.label} ({PLATFORMS[d.platform] ?? d.platform})
              </option>
            ))}
          </NativeSelect>
          <p id={`${ids}-help`} className="muted">
            {item.brand_id != null && `Brand paket: ${item.brand_id}. `}
            {item.brand_id == null && item.package_id != null && (
              <strong>Paket ini tidak menyebut brand, jadi belum punya tujuan publikasi. </strong>
            )}
            Hanya tujuan yang aktif dan punya kredensial yang tampil. Satu keputusan untuk satu tujuan.
            {options.length === 0 && item.package_id == null && " Tambahkan tujuan di Pengaturan."}
          </p>
          <label htmlFor={`${ids}-reason`}>
            Alasan {item.qc_passed ? "(opsional)" : "(wajib untuk override QC)"}
          </label>
          <Input
            id={`${ids}-reason`}
            name="reason"
            autoComplete="off"
            value={reason}
            maxLength={2000}
            onChange={(e) => setReason(e.target.value)}
          />
          <PublishFields
            metadata={item.publish_metadata}
            hasThumbnail={item.has_thumbnail}
            {...{ edits, setEdits, publishAt, setPublishAt }}
          />
          {!item.qc_passed && <p id={`${ids}-closed`}>Persetujuan biasa ditutup karena QC gagal.</p>}
          <div className="actions">
            <Confirm
              title={`Setujui untuk ${destinationName}?`}
              label="Setujui"
              onConfirm={() => void decide("APPROVED")}
              trigger={
                <Button
                  aria-label={`Setujui ${item.title}`}
                  aria-describedby={why}
                  disabled={busy || !valid || published || !item.qc_passed}
                >
                  Setujui
                </Button>
              }
            >
              Anda menyetujui &ldquo;{item.title}&rdquo; untuk {destinationName}. Keputusan ini final.
            </Confirm>
            {!item.qc_passed && (
              <Confirm
                title={`Setujui ${item.title} dengan override QC?`}
                label="Override QC dan setujui"
                onConfirm={() => void decide("APPROVED", true)}
                trigger={
                  <Button
                    variant="outline"
                    aria-label={`Override QC dan setujui ${item.title}`}
                    aria-describedby={`${ids}-closed`}
                    disabled={busy || !valid || published || !reason.trim()}
                  >
                    Override QC dan setujui
                  </Button>
                }
              >
                QC gagal dengan temuan: {qcFailures.join(" ")} Alasan override Anda akan dicatat bersama
                artifact dan hasil QC yang ditinjau. Pastikan koreksi memang tidak diperlukan sebelum
                melanjutkan.
              </Confirm>
            )}
            <Confirm
              title={`Tolak untuk ${destinationName}?`}
              label="Tolak"
              destructive
              onConfirm={() => void decide("REJECTED")}
              trigger={
                <Button
                  variant="outline"
                  aria-label={`Tolak ${item.title}`}
                  aria-describedby={why}
                  disabled={busy || !valid || published}
                >
                  Tolak
                </Button>
              }
            >
              Anda menolak &ldquo;{item.title}&rdquo; untuk {destinationName}. Keputusan ini final.
            </Confirm>
            <Confirm
              title={`Serahkan ke publikasi di ${destinationName}?`}
              label="Serahkan"
              onConfirm={() =>
                void send(() =>
                  unwrap(
                    api.POST("/v1/owner/publications", {
                      body: { artifact_id: artifact.id, destination, ...planOf(edits, publishAt) },
                    }),
                  ),
                )
              }
              trigger={
                <Button
                  variant="outline"
                  aria-label={`Serahkan ${item.title} ke publikasi`}
                  aria-describedby={why}
                  disabled={busy || !valid || published || governing?.decision !== "APPROVED"}
                >
                  Serahkan ke publikasi
                </Button>
              }
            >
              &ldquo;{item.title}&rdquo; akan diserahkan ke {destinationName} untuk diunggah. Penyerahan
              ini final.
            </Confirm>
          </div>
          <p role="status" aria-live="polite" className="empty:mb-0">
            {busy ? "Mengirim…" : ""}
          </p>
          {published && (
            <p id={`${ids}-final`}>Sudah diserahkan ke tujuan ini; keputusannya final.</p>
          )}
          {error && <Failure error={error} onRetry={() => last.current && void send(last.current)} />}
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
          {items.length} output Video Studio menunggu keputusan Anda di tab Terbit masing-masing:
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
export function Review({ chosen, videoId, studio }: { chosen?: string; videoId?: string; studio?: boolean }) {
  const [query, setQuery] = useHashQuery();
  const before = query.get("before") ?? undefined;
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
  const reloadNote = !reloading ? "" : list.data !== asked?.data ? "Antrean dimuat ulang." : "Memuat ulang…";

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
          Muat ulang
        </Button>
      </p>
      <p role="status" aria-live="polite" className="muted empty:mb-0">
        {reloadNote}
      </p>
      <Loaded resource={list} what="antrean review">
        {(page) => (
          <>
            {page.items.length === 0 && (
              <p className="empty">
                {videoId
                  ? "Belum ada hasil render untuk Video ini. Hasilnya muncul di sini setelah video dirender dan diperiksa QC."
                  : "Belum ada yang perlu ditinjau. Output muncul di sini setelah produksinya selesai dan diperiksa QC."}
                {studio === false && " Output Video Studio ditinjau di tab Terbit halaman Studio-nya."}
              </p>
            )}
            {studio === false && page.items.length === 0 && <StudioWaiting />}
            {page.items.map((item) => (
              <Output
                key={item.artifact.id}
                item={item}
                destinations={destinations.data ?? []}
                chosen={item.artifact.id === chosen}
                done={list.reload}
              />
            ))}
            <Pager cursor={before} next={page.next} onChange={(cursor) => setQuery({ before: cursor })} />
          </>
        )}
      </Loaded>
    </>
  );
}
