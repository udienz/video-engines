import { useCallback } from "react";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { translate } from "../i18n";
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
    <Loaded resource={asset} what={translate("aset")}>
      {(detail: AssetDetail) => {
        const versions = detail.version_list ?? [];
        const latest = versions.find((item) => item.version === detail.latest_version) ?? versions[0];
        if (!latest) {
          return <p className="empty">{translate("{name} belum punya versi.", { name: detail.name })}</p>;
        }
        return (
          <Panel
            icon="shield"
            title={detail.name}
            note={translate("{category} · versi {version} · diperbarui {when}", {
              category: detail.category,
              version: latest.version,
              when: when(latest.created_at),
            })}
            link={{ href: `#/visual-assets/assets/${detail.id}`, label: translate("Buka aset") }}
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
    <Loaded resource={version} what={translate("versi")}>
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
  const [query, setQuery] = useHashQuery();
  const state = query.get("state") === "quarantined" ? "quarantined" : "draft";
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
        note={translate(
          "Versi yang belum diputuskan. Pratinjau dirender dulu, lalu putuskan dengan alasan yang tercatat.",
        )}
      >
        <div className="filter">
          <label>
            <span className="sr-only">{translate("Status versi terbaru")}</span>
            <NativeSelect
              value={state}
              onChange={(event) => setQuery({ state: event.target.value === "draft" ? undefined : event.target.value })}
            >
              <option value="draft">{translate("Menunggu tinjauan (draf)")}</option>
              <option value="quarantined">{translate("Karantina")}</option>
            </NativeSelect>
          </label>
          <Refresh onRefresh={assets.reload} />
        </div>
        {assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
        {assets.data && assets.data.items.length === 0 && (
          <p className="empty">
            {translate("Tidak ada versi berstatus {state}. Semua yang ada sudah diputuskan.", {
              state: state === "draft" ? translate("draf") : translate("karantina"),
            })}
          </p>
        )}
      </Panel>
      {assets.data?.items.map((asset) => (
        <ReviewCard key={asset.id} assetId={asset.id} changed={assets.reload} />
      ))}
    </div>
  );
}
