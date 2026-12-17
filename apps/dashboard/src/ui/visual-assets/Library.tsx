import { useCallback, useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { Code, Failure, Pager, Panel } from "../parts";
import { when } from "../format";
import {
  VERSION_STATUS_LABEL,
  artifactUrl,
  formatLabel,
  useOnce,
  versionTone,
  type Asset,
  type Status,
} from "./api";
import { Refresh, VaBadge } from "./parts";

/** One asset card: its still when there is one, and what state its newest version is in. */
function Card({ asset }: { asset: Asset }) {
  const thumb = asset.thumbnail_artifact_id ? artifactUrl(asset.thumbnail_artifact_id) : undefined;
  return (
    <li className="va-card">
      <a
        href={`#/visual-assets/assets/${asset.id}`}
        className="va-thumb"
        aria-label={`Buka ${asset.name}`}
      >
        {thumb ? <img src={thumb} alt={`Pratinjau ${asset.name}`} loading="lazy" /> : <span>Belum ada pratinjau</span>}
      </a>
      <div className="va-card-body">
        <h3>
          <a href={`#/visual-assets/assets/${asset.id}`}>{asset.name}</a>
        </h3>
        <p className="muted m-0">
          {asset.category} · {(asset.formats ?? []).map(formatLabel).join(", ") || "format belum ada"}
        </p>
        <div className="va-row">
          {asset.status ? (
            <VaBadge
              label={VERSION_STATUS_LABEL[asset.status] ?? asset.status}
              tone={versionTone(asset.status)}
            />
          ) : (
            <VaBadge label="Tanpa versi" tone="plain" />
          )}
          <span className="muted">
            {asset.versions} versi · {when(asset.updated_at)}
          </span>
        </div>
      </div>
    </li>
  );
}

export function Library({ status }: { status: Status | undefined }) {
  const [query, setQuery] = useHashQuery();
  const q = query.get("q") ?? "";
  const category = query.get("category") ?? "";
  const formatChoice = query.get("format") ?? "";
  const state = query.get("status") ?? "";
  const tag = query.get("tag") ?? "";
  const cursor = query.get("cursor") ?? undefined;
  const searchId = useId();
  const nextId = useId();

  const assets = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets", {
            params: {
              query: {
                q: q || undefined,
                category: category || undefined,
                format: formatChoice || undefined,
                status: (state || undefined) as "draft" | undefined,
                tag: tag || undefined,
                cursor: cursor || undefined,
                limit: 24,
              },
            },
          }),
        ),
      [q, category, formatChoice, state, tag, cursor],
    ),
  );

  return (
    <Panel
      icon="inbox"
      title="Asset Library"
      note={`${status?.counts.assets ?? 0} aset terdaftar, ${status?.counts.approved ?? 0} disetujui, ${status?.counts.quarantined ?? 0} di karantina.`}
      link={{ href: "#/visual-assets/import", label: "Impor aset" }}
    >
      <form
        className="filter"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery({ cursor: undefined });
        }}
      >
        <label htmlFor={searchId} className="sr-only">
          Cari aset
        </label>
        <Input
          id={searchId}
          type="search"
          placeholder="Cari nama atau slug"
          defaultValue={q}
          onBlur={(event) => setQuery({ q: event.target.value, cursor: undefined })}
        />
        <label htmlFor={nextId} className="sr-only">
          Kategori
        </label>
        <Input
          id={nextId}
          placeholder="Kategori"
          defaultValue={category}
          onBlur={(event) => setQuery({ category: event.target.value, cursor: undefined })}
        />
        <label>
          <span className="sr-only">Status versi terbaru</span>
          <select
            value={state}
            onChange={(event) => setQuery({ status: event.target.value, cursor: undefined })}
          >
            <option value="">Semua status</option>
            <option value="draft">Draf</option>
            <option value="approved">Disetujui</option>
            <option value="quarantined">Karantina</option>
            <option value="deprecated">Usang</option>
          </select>
        </label>
        <Button type="submit" variant="outline">
          Terapkan
        </Button>
        <Refresh onRefresh={assets.reload} />
      </form>

      {assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
      {assets.data && assets.data.items.length === 0 && (
        <p className="empty">
          Tidak ada aset yang cocok. Ubah filter, atau{" "}
          <a href="#/visual-assets/import">impor aset baru</a>.
        </p>
      )}
      {assets.data && assets.data.items.length > 0 && (
        <ul className="va-grid">
          {assets.data.items.map((asset) => (
            <Card key={asset.id} asset={asset} />
          ))}
        </ul>
      )}
      {assets.data && (
        <Pager
          cursor={cursor}
          next={assets.data.next_cursor ?? null}
          onChange={(next) => setQuery({ cursor: next })}
        />
      )}
      {!assets.data && !assets.error && (
        <p className="loading" role="status">
          Memuat aset…
        </p>
      )}
      <p className="muted">
        <Code>/v1/owner/visual-assets</Code> menyaring nama, kategori, format, tag, dan status versi
        terbaru.
      </p>
    </Panel>
  );
}
