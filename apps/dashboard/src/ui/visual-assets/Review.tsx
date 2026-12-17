import { useCallback, useState } from "react";
import { api, unwrap } from "../../api/client";
import { Failure, Loaded, Panel } from "../parts";
import { when } from "../format";
import { useOnce, type AssetDetail, type VersionDetail } from "./api";
import { PreviewPanel, Refresh } from "./parts";
import { VersionPanel } from "./VersionPanel";

/** One asset waiting for a decision, with its newest version's preview and checks. */
function ReviewCard({ assetId, changed }: { assetId: string; changed: () => void }) {
  const asset = useOnce(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/visual-assets/{asset_id}", { params: { path: { asset_id: assetId } } })),
      [assetId],
    ),
  );
  const { reload } = asset;
  return (
    <Loaded resource={asset} what="aset">
      {(detail: AssetDetail) => {
        const versions = detail.version_list ?? [];
        const latest = versions.find((item) => item.version === detail.latest_version) ?? versions[0];
        if (!latest) {
          return <p className="empty">{detail.name} belum punya versi.</p>;
        }
        return (
          <Panel
            icon="shield"
            title={detail.name}
            note={`${detail.category} · versi ${latest.version} · diperbarui ${when(latest.created_at)}`}
            link={{ href: `#/visual-assets/assets/${detail.id}`, label: "Buka aset" }}
          >
            <LatestVersion
              versionId={latest.id}
              changed={() => {
                reload();
                changed();
              }}
            />
          </Panel>
        );
      }}
    </Loaded>
  );
}

function LatestVersion({ versionId, changed }: { versionId: string; changed: () => void }) {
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
    <Loaded resource={version} what="versi">
      {(detail: VersionDetail) => (
        <div className="grid gap-3">
          <PreviewPanel version={detail} />
          <VersionPanel version={detail} changed={changed} />
        </div>
      )}
    </Loaded>
  );
}

export function Review() {
  const [state, setState] = useState<"draft" | "quarantined">("draft");
  const assets = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets", {
            params: { query: { status: state, limit: 12 } },
          }),
        ),
      [state],
    ),
  );
  return (
    <div className="grid gap-3">
      <Panel
        icon="shield"
        title="Quality Review"
        note="Versi yang belum diputuskan. Pratinjau dirender dulu, lalu putuskan dengan alasan yang tercatat."
      >
        <div className="filter">
          <label>
            <span className="sr-only">Status versi terbaru</span>
            <select
              value={state}
              onChange={(event) => setState(event.target.value as "draft" | "quarantined")}
            >
              <option value="draft">Menunggu tinjauan (draf)</option>
              <option value="quarantined">Karantina</option>
            </select>
          </label>
          <Refresh onRefresh={assets.reload} />
        </div>
        {assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
        {assets.data && assets.data.items.length === 0 && (
          <p className="empty">
            Tidak ada versi berstatus {state === "draft" ? "draf" : "karantina"}. Semua yang ada sudah
            diputuskan.
          </p>
        )}
      </Panel>
      {assets.data?.items.map((asset) => (
        <ReviewCard key={asset.id} assetId={asset.id} changed={assets.reload} />
      ))}
    </div>
  );
}
