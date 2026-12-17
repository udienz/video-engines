import { useCallback } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useHashQuery, useResource } from "../hooks";
import { Code, Loaded, Panel } from "../parts";
import { when } from "../format";
import { formatLabel, type AssetDetail } from "./api";
import { Facts, PreviewPanel, SavedPreview, VersionStill, VaBadge } from "./parts";
import { RevisionForm, VersionList, VersionPanel } from "./VersionPanel";

function VersionSection({
  asset,
  versionId,
  changed,
}: {
  asset: AssetDetail;
  versionId: string;
  changed: () => void;
}) {
  const version = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/versions/{version_id}", {
            params: { path: { version_id: versionId } },
          }),
        ),
      [versionId],
    ),
  );
  const reloadAll = () => {
    version.reload();
    changed();
  };
  return (
    <Loaded resource={version} what="versi">
      {(detail) => (
        <>
          <PreviewPanel version={detail} />
          <VersionPanel version={detail} changed={reloadAll} />
          <h4>Revisi baru</h4>
          <p className="muted">
            Versi lama tidak pernah berubah. Revisi menjadi versi baru dengan berkasnya sendiri.
          </p>
          <RevisionForm asset={asset} done={reloadAll} />
        </>
      )}
    </Loaded>
  );
}

/** One side of the comparison: the version's own bytes and the last preview the renderer made. */
function CompareFigure({ versionId }: { versionId: string }) {
  const version = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/versions/{version_id}", {
            params: { path: { version_id: versionId } },
          }),
        ),
      [versionId],
    ),
  );
  return (
    <Loaded resource={version} what="versi">
      {(detail) => (
        <figure>
          <figcaption>
            Versi {detail.version}{" "}
            <VaBadge label={detail.status} tone={detail.status === "approved" ? "good" : "warn"} />
          </figcaption>
          <SavedPreview versionId={detail.id} alt={`Pratinjau versi ${detail.version}`} />
          <VersionStill version={detail} alt={`Berkas asli versi ${detail.version}`} />
          <p className="va-stage-note">
            {formatLabel(detail.format)} · {detail.sha256.slice(0, 16)}… · {when(detail.created_at)}
          </p>
        </figure>
      )}
    </Loaded>
  );
}

export function AssetPage({ assetId }: { assetId: string }) {
  const [query, setQuery] = useHashQuery();
  const asset = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/{asset_id}", { params: { path: { asset_id: assetId } } }),
        ),
      [assetId],
    ),
  );
  const { reload } = asset;
  const compareId = query.get("compare") ?? undefined;

  return (
    <Loaded resource={asset} what="aset">
      {(detail) => {
        const versions = detail.version_list ?? [];
        const latest = versions.find((item) => item.version === detail.latest_version) ?? versions[0];
        const chosenId = query.get("v") ?? latest?.id;
        const changed = reload;
        return (
          <div className="grid gap-3">
            <Panel
              icon="inbox"
              title={detail.name}
              note={detail.description ?? `${detail.category} · ${detail.versions} versi`}
              link={{ href: "#/visual-assets/library", label: "Asset Library" }}
            >
              <Facts
                rows={[
                  ["Slug", <Code key="slug">{detail.slug}</Code>],
                  ["Kategori", detail.category],
                  ["Format", (detail.formats ?? []).map(formatLabel).join(", ") || "belum ada"],
                  ["Tag", detail.tags.length ? detail.tags.join(", ") : "—"],
                  ["Dibuat", when(detail.created_at)],
                  ["Diperbarui", when(detail.updated_at)],
                  ["Versi terbaru", latest ? `Versi ${latest.version}` : "belum ada"],
                ]}
              />
            </Panel>

            <Panel icon="layers" title="Versi" note="Pilih versi untuk diperiksa, dirender, atau ditinjau.">
              <VersionList assetId={detail.id} chosen={chosenId} onChoose={(id) => setQuery({ v: id })} />
            </Panel>

            {chosenId ? (
              <Panel icon="play" title="Pratinjau dan validasi versi terpilih">
                <VersionSection asset={detail} versionId={chosenId} changed={changed} />
              </Panel>
            ) : (
              <p className="empty">Aset ini belum punya versi. Tambahkan satu lewat Impor Aset.</p>
            )}

            {compareId && compareId !== chosenId && (
              <Panel
                icon="layers"
                title="Perbandingan versi"
                note="Dua versi dari aset yang sama, masing-masing dari berkasnya sendiri."
                link={{ href: "#/visual-assets/playground", label: "Playground" }}
              >
                <div className="va-compare">
                  <CompareFigure versionId={chosenId} />
                  <CompareFigure versionId={compareId} />
                </div>
                <div className="actions">
                  <Button variant="outline" type="button" onClick={() => setQuery({ compare: undefined })}>
                    Tutup perbandingan
                  </Button>
                </div>
              </Panel>
            )}

            <p className="muted">
              Bandingkan versi dengan menambahkan <Code>?compare=&lt;version_id&gt;</Code> pada alamat
              halaman ini; tautan itu bisa dibagikan.
            </p>
          </div>
        );
      }}
    </Loaded>
  );
}
