import { useCallback, useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Loaded, Panel } from "../parts";
import { when } from "../format";
import {
  formatLabel,
  useOnce,
  versionStatusLabel,
  versionTone,
  type VersionDetail,
} from "./api";
import { PreviewPanel, VaBadge } from "./parts";
import { VersionPanel } from "./VersionPanel";

const WORK = "/v1/owner/visual-assets/work";

function ChosenVersion({ versionId, onCompare }: { versionId: string; onCompare: () => void }) {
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
          <div className="actions">
            <Button variant="outline" type="button" onClick={onCompare}>
              {translate("Bandingkan dengan versi lain")}
            </Button>
          </div>
          <VersionPanel version={detail} changed={version.reload} />
        </div>
      )}
    </Loaded>
  );
}

function VersionPicker({ assetId, chosen, onChoose }: { assetId: string; chosen?: string; onChoose: (id: string) => void }) {
  const asset = useOnce(
    useCallback(
      () =>
        unwrap(api.GET("/v1/owner/visual-assets/{asset_id}", { params: { path: { asset_id: assetId } } })),
      [assetId],
    ),
  );
  return (
    <Loaded resource={asset} what={translate("versi aset")}>
      {(detail) => (
        <ul className="va-list">
          {(detail.version_list ?? []).map((version) => (
            <li key={version.id} className="va-row">
              <strong>{translate("Versi {version}", { version: version.version })}</strong>
              <VaBadge label={versionStatusLabel(version.status)} tone={versionTone(version.status)} />
              <Code>{formatLabel(version.format)}</Code>
              <span className="muted">{when(version.created_at)}</span>
              <span className="spacer" />
              <Button
                type="button"
                variant={chosen === version.id ? "default" : "outline"}
                onClick={() => onChoose(version.id)}
              >
                {chosen === version.id ? translate("Di playground") : translate("Buka")}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Loaded>
  );
}

export function Playground() {
  const [query, setQuery] = useHashQuery();
  const searchId = useId();
  const assetId = query.get("asset") ?? undefined;
  const versionId = query.get("v") ?? undefined;
  const q = query.get("q") ?? "";
  const assets = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets", {
            params: { query: { q: q || undefined, limit: 12 } },
          }),
        ),
      [q],
    ),
  );

  return (
    <div className="grid gap-3">
      <Panel
        icon="play"
        title="Playground"
        note={translate("Pilih aset dan versi, lalu render pratinjau lewat worker yang sama dengan produksi.")}
      >
        <form
          className="filter"
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery({ q: (new FormData(event.currentTarget).get("q") as string) || undefined });
          }}
        >
          <label htmlFor={searchId} className="sr-only">
            {translate("Cari aset")}
          </label>
          <Input
            id={searchId}
            name="q"
            type="search"
            defaultValue={q}
            placeholder={translate("Cari aset untuk dibuka")}
          />
          <Button type="submit" variant="outline">
            {translate("Cari")}
          </Button>
        </form>
        {assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
        {assets.data && assets.data.items.length === 0 && (
          <p className="empty">{translate("Tidak ada aset yang cocok.")}</p>
        )}
        {assets.data && assets.data.items.length > 0 && (
          <ul className="va-list">
            {assets.data.items.map((asset) => (
              <li key={asset.id} className="va-row">
                <strong>{asset.name}</strong>
                <span className="muted">
                  {translate("{category} · {count} versi", {
                    category: asset.category,
                    count: asset.versions,
                  })}
                </span>
                <span className="spacer" />
                <Button
                  type="button"
                  variant={asset.id === assetId ? "default" : "outline"}
                  onClick={() => setQuery({ asset: asset.id, v: undefined })}
                >
                  {asset.id === assetId ? translate("Dipilih") : translate("Pilih")}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {assetId && (
        <Panel
          icon="layers"
          title={translate("Versi")}
          note={translate("Hanya versi yang Anda pilih yang dirender.")}
          link={
            versionId
              ? { href: `#/visual-assets/assets/${assetId}`, label: translate("Buka aset") }
              : undefined
          }
        >
          <VersionPicker assetId={assetId} chosen={versionId} onChoose={(id) => setQuery({ v: id })} />
        </Panel>
      )}

      {versionId && (
        <Panel
          icon="frame"
          title={translate("Pratinjau render")}
          note={translate("Hasil renderer sebenarnya, disimpan sebagai job.")}
        >
          <ChosenVersion
            versionId={versionId}
            onCompare={() => setQuery({ compare: versionId })}
          />
        </Panel>
      )}

      {!versionId && (
        <p className="muted">
          {translate("Pilih aset, lalu satu versi. Pratinjau 2D memakai komposisi gambar; model 3D dirender lewat jalur")}{" "}
          <Code>{WORK}</Code> {translate("yang sama dengan produksi.")}
        </p>
      )}
    </div>
  );
}
