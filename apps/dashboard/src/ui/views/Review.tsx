import { useCallback, useEffect, useId, useRef, useState } from "react";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { size, when } from "../format";
import { useResource } from "../hooks";
import { jobRef } from "../labels";
import { Badge, Failure, Loaded, Pager, Panel, Table } from "../parts";

type Item = Schemas["Review"];

function Output({ item, chosen, done }: { item: Item; chosen: boolean; done: () => void }) {
  const [destination, setDestination] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const ids = useId();
  const card = useRef<HTMLDivElement>(null);
  const { artifact } = item;
  const valid = /^[a-z][a-z0-9_-]{0,62}$/.test(destination);
  // Decisions arrive newest first, so the first one for a destination governs it.
  const governing = item.decisions.find((d) => d.destination === destination);
  const published = item.publications.some((p) => p.destination === destination);

  // "Tinjau QC" leads to one output; show it first.
  useEffect(() => {
    if (chosen) card.current?.scrollIntoView?.({ block: "start" });
  }, [chosen]);

  async function send(action: () => Promise<unknown>) {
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

  const decide = (decision: "APPROVED" | "REJECTED") =>
    send(() =>
      unwrap(
        api.POST("/v1/owner/approvals", {
          body: { artifact_id: artifact.id, destination, decision, reason: reason || null },
        }),
      ),
    );

  return (
    <div ref={card}>
      <Panel
        icon="shield"
        title={item.title}
        note={jobRef({ package_id: item.package_id, id: item.workflow_instance_id })}
        link={{ href: `#/jobs/${item.workflow_instance_id}`, label: "Lihat job" }}
      >
        <p>
          <span className={`badge ${item.qc_passed ? "good" : "bad"}`}>
            {item.qc_passed ? "QC lolos" : "QC gagal"}
          </span>{" "}
          {artifact.artifact_type}, {size(artifact.size_bytes)}, SHA-256{" "}
          <code title={artifact.sha256 ?? ""}>{artifact.sha256?.slice(0, 16)}</code>
        </p>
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
              columns={["Aturan", "Hasil", "Diharapkan", "Terukur"]}
              empty="Tidak ada temuan."
              rows={result.findings.map((finding, index) => ({
                key: index,
                cells: [
                  <code>{String(finding.rule)}</code>,
                  finding.passed ? "Lolos" : "Gagal",
                  String(finding.expected ?? ""),
                  String(finding.actual ?? ""),
                ],
              }))}
            />
            <p>
              <a href={contentUrl(result.report_artifact_id)}>Laporan lengkap</a>
            </p>
          </div>
        ))}
        <h3>Keputusan dan penyerahan</h3>
        <Table
          caption={`Keputusan untuk ${item.title}`}
          columns={["Tujuan", "Keputusan", "Oleh", "Alasan", "Waktu"]}
          empty="Belum ada keputusan."
          rows={item.decisions.map((d) => ({
            key: d.id,
            cells: [
              d.destination,
              <Badge value={d.decision} />,
              d.decided_by,
              d.reason ?? "",
              when(d.created_at),
            ],
          }))}
        />
        {item.publications.map((p) => (
          <p key={p.id}>
            Diserahkan ke <strong>{p.destination}</strong> pada {when(p.created_at)}.
          </p>
        ))}
        <form className="decision" onSubmit={(e) => e.preventDefault()}>
          <label htmlFor={`${ids}-destination`}>Tujuan publikasi</label>
          <input
            id={`${ids}-destination`}
            value={destination}
            maxLength={63}
            aria-describedby={`${ids}-help`}
            onChange={(e) => setDestination(e.target.value)}
          />
          <p id={`${ids}-help`} className="muted">
            Huruf kecil, angka, tanda hubung, garis bawah. Satu keputusan untuk satu tujuan.
          </p>
          <label htmlFor={`${ids}-reason`}>Alasan (opsional)</label>
          <input
            id={`${ids}-reason`}
            value={reason}
            maxLength={2000}
            onChange={(e) => setReason(e.target.value)}
          />
          {!item.qc_passed && <p>Persetujuan ditutup karena pemeriksaan kualitas gagal.</p>}
          <div className="actions">
            <button
              type="button"
              className="primary"
              disabled={busy || !valid || published || !item.qc_passed}
              onClick={() => decide("APPROVED")}
            >
              Setujui
            </button>
            <button
              type="button"
              disabled={busy || !valid || published}
              onClick={() => decide("REJECTED")}
            >
              Tolak
            </button>
            <button
              type="button"
              disabled={busy || !valid || published || governing?.decision !== "APPROVED"}
              onClick={() =>
                send(() =>
                  unwrap(
                    api.POST("/v1/owner/publications", {
                      body: { artifact_id: artifact.id, destination },
                    }),
                  ),
                )
              }
            >
              Serahkan ke publikasi
            </button>
          </div>
          {busy && <p role="status">Mengirim…</p>}
          {published && <p>Sudah diserahkan ke tujuan ini; keputusannya final.</p>}
          {error && <Failure error={error} />}
        </form>
      </Panel>
    </div>
  );
}

export function Review({ chosen }: { chosen?: string }) {
  const [before, setBefore] = useState<string>();
  const list = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/reviews", { params: { query: { limit: 10, before } } })),
      [before],
    ),
    // A page being decided on should not move under the owner.
    false,
  );

  return (
    <>
      <p>
        <button type="button" onClick={list.reload}>
          Muat ulang
        </button>
      </p>
      <Loaded resource={list} what="antrean review">
        {(page) => (
          <>
            {page.items.length === 0 && (
              <p className="empty">
                Belum ada yang perlu ditinjau. Output muncul di sini setelah produksinya selesai
                dan diperiksa QC.
              </p>
            )}
            {page.items.map((item) => (
              <Output
                key={item.artifact.id}
                item={item}
                chosen={item.artifact.id === chosen}
                done={list.reload}
              />
            ))}
            <Pager cursor={before} next={page.next} onChange={setBefore} />
          </>
        )}
      </Loaded>
    </>
  );
}
