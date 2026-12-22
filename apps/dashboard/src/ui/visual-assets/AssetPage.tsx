import { useCallback } from "react";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { translate } from "../i18n";
import { Code, Loaded, Panel } from "../parts";
import { when } from "../format";
import {
  formatLabel,
  useOnce,
  type AssetDetail,
} from "./api";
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
  const version = useOnce(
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
    <Loaded resource={version} what={translate("versi")}>
      {(detail) => (
        <>
          <PreviewPanel version={detail} />
          <VersionPanel version={detail} changed={reloadAll} />
          <h4>{translate("Revisi baru")}</h4>
          <p className="muted">
            {translate("Versi lama tidak pernah berubah. Revisi menjadi versi baru dengan berkasnya sendiri.")}
          </p>
          <RevisionForm asset={asset} done={reloadAll} />
        </>
      )}
    </Loaded>
  );
}

/** One side of the comparison: the version's own bytes and the last preview the renderer made. */
function CompareFigure({ versionId }: { versionId: string }) {
  const version = useOnce(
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
    <Loaded resource={version} what={translate("versi")}>
      {(detail) => (
        <figure>
          <figcaption>
            {translate("Versi {version}", { version: detail.version })}{" "}
            <VaBadge label={detail.status} tone={detail.status === "approved" ? "good" : "warn"} />
          </figcaption>
          <SavedPreview
            versionId={detail.id}
            alt={translate("Pratinjau versi {version}", { version: detail.version })}
          />
          <VersionStill
            version={detail}
            alt={translate("Berkas asli versi {version}", { version: detail.version })}
          />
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
  const asset = useOnce(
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
    <Loaded resource={asset} what={translate("aset")}>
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
              note={
                detail.description ??
                translate("{category} · {count} versi", {
                  category: detail.category,
                  count: detail.versions,
                })
              }
              link={{ href: "#/visual-assets/library", label: translate("Asset Library") }}
            >
              <Facts
                rows={[
                  [translate("Slug"), <Code key="slug">{detail.slug}</Code>],
                  [translate("Kategori"), detail.category],
                  [
                    translate("Format"),
                    (detail.formats ?? []).map(formatLabel).join(", ") || translate("belum ada"),
                  ],
                  [translate("Tag"), detail.tags.length ? detail.tags.join(", ") : "—"],
                  [translate("Dibuat"), when(detail.created_at)],
                  [translate("Diperbarui"), when(detail.updated_at)],
                  [
                    translate("Versi terbaru"),
                    latest ? translate("Versi {version}", { version: latest.version }) : translate("belum ada"),
                  ],
                ]}
              />
            </Panel>

            <Panel
              icon="layers"
              title={translate("Versi")}
              note={translate("Pilih versi untuk diperiksa, dirender, atau ditinjau.")}
            >
              <VersionList versions={versions} chosen={chosenId} onChoose={(id) => setQuery({ v: id })} />
            </Panel>

            {chosenId ? (
              <Panel icon="play" title={translate("Pratinjau dan validasi versi terpilih")}>
                <VersionSection asset={detail} versionId={chosenId} changed={changed} />
              </Panel>
            ) : (
              <p className="empty">
                {translate("Aset ini belum punya versi. Tambahkan satu lewat Impor Aset.")}
              </p>
            )}

            {compareId && compareId !== chosenId && (
              <Panel
                icon="layers"
                title={translate("Perbandingan versi")}
                note={translate("Dua versi dari aset yang sama, masing-masing dari berkasnya sendiri.")}
                link={{ href: "#/visual-assets/playground", label: "Playground" }}
              >
                <div className="va-compare">
                  <CompareFigure versionId={chosenId} />
                  <CompareFigure versionId={compareId} />
                </div>
                <div className="actions">
                  <Button variant="outline" type="button" onClick={() => setQuery({ compare: undefined })}>
                    {translate("Tutup perbandingan")}
                  </Button>
                </div>
              </Panel>
            )}

            <p className="muted">
              {translate("Bandingkan versi dengan menambahkan")} <Code>?compare=&lt;version_id&gt;</Code>{" "}
              {translate("pada alamat halaman ini; tautan itu bisa dibagikan.")}
            </p>
          </div>
        );
      }}
    </Loaded>
  );
}
