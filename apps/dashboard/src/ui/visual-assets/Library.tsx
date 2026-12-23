import { useCallback, useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { translate } from "../i18n";
import { Failure, Pager, Panel } from "../parts";
import { when } from "../format";
import {
  artifactUrl,
  formatLabel,
  useOnce,
  versionStatusLabel,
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
        aria-label={translate("Buka {name}", { name: asset.name })}
      >
        {thumb ? (
          <img src={thumb} alt={translate("Pratinjau {name}", { name: asset.name })} loading="lazy" />
        ) : (
          <span>{translate("Belum ada pratinjau")}</span>
        )}
      </a>
      <div className="va-card-body">
        <h3>
          <a href={`#/visual-assets/assets/${asset.id}`}>{asset.name}</a>
        </h3>
        <p className="muted m-0">
          {asset.category} · {(asset.formats ?? []).map(formatLabel).join(", ") || translate("format belum ada")}
        </p>
        <div className="va-row">
          {asset.status ? (
            <VaBadge label={versionStatusLabel(asset.status)} tone={versionTone(asset.status)} />
          ) : (
            <VaBadge label={translate("Tanpa versi")} tone="plain" />
          )}
          <span className="muted">
            {translate("{count} versi", { count: asset.versions })} · {when(asset.updated_at)}
          </span>
        </div>
      </div>
    </li>
  );
}

export function Library({ status }: { status: Status | undefined }) {
  const [query, setQuery] = useHashQuery();
  const q = query.get("q") ?? "";
  const view = useView("visual_assets", {
    filters: ["status", "category"],
    sorts: ["name", "category", "status", "versions", "created", "updated"],
  });
  const { category, status: state } = view.filters;
  const { sort, order } = view;
  const formatChoice = query.get("format") ?? "";
  const tag = query.get("tag") ?? "";
  const cursor = query.get("cursor") ?? undefined;
  const searchId = useId();
  const nextId = useId();

  const load = useCallback(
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
                sort: sort as "name",
                order,
              },
            },
          }),
        ),
      [q, category, formatChoice, state, tag, cursor, sort, order],
  );
  const assets = useOnce(useWhenReady(view.ready, load));

  return (
    <Panel
      icon="inbox"
      title="Asset Library"
      note={translate(
        "{registered} aset terdaftar, {approved} disetujui, {quarantined} di karantina.",
        {
          registered: status?.counts.assets ?? 0,
          approved: status?.counts.approved ?? 0,
          quarantined: status?.counts.quarantined ?? 0,
        },
      )}
      link={{ href: "#/visual-assets/import", label: translate("Impor aset") }}
    >
      <form
        className="filter"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const text = (name: string) => String(form.get(name) ?? "").trim();
          setQuery({ q: text("q"), cursor: undefined });
          // Searching alone does not turn a linked filter into a remembered one.
          if (text("category") !== category) view.setFilters({ category: text("category") });
        }}
      >
        <label htmlFor={searchId} className="sr-only">
          {translate("Cari aset")}
        </label>
        {/* Keyed by the address, so a back navigation shows the text that is being searched. */}
        <Input
          key={`q-${q}`}
          id={searchId}
          name="q"
          type="search"
          placeholder={translate("Cari nama atau slug")}
          defaultValue={q}
        />
        <label htmlFor={nextId} className="sr-only">
          {translate("Kategori")}
        </label>
        <Input
          key={`category-${category}`}
          id={nextId}
          name="category"
          placeholder={translate("Kategori")}
          defaultValue={category}
        />
        <Button type="submit" variant="outline">
          {translate("Cari")}
        </Button>
        <div className="min-w-0">
          <NativeSelect
            aria-label={translate("Status versi terbaru")}
            value={state}
            onChange={(event) => view.setFilters({ status: event.target.value })}
          >
            <option value="">{translate("Semua status")}</option>
            <option value="draft">{translate("Draf")}</option>
            <option value="approved">{translate("Disetujui")}</option>
            <option value="quarantined">{translate("Karantina")}</option>
            <option value="deprecated">{translate("Usang")}</option>
          </NativeSelect>
        </div>
        <Refresh onRefresh={assets.reload} />
      </form>
      <ViewOptions
        view={view}
        sorts={[
          ["updated:desc", translate("Terakhir diperbarui")],
          ["created:asc", translate("Paling lama dibuat")],
          ["name:asc", translate("Nama A–Z")],
          ["name:desc", translate("Nama Z–A")],
          ["category:asc", translate("Kategori A–Z")],
          ["status:asc", translate("Status A–Z")],
          ["versions:desc", translate("Versi terbanyak")],
        ]}
      />

      {assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
      {assets.data && assets.data.items.length === 0 && (
        <p className="empty">
          {translate("Tidak ada aset yang cocok. Ubah filter, atau")}{" "}
          <a href="#/visual-assets/import">{translate("impor aset baru")}</a>.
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
          {translate("Memuat aset…")}
        </p>
      )}
      <p className="muted">
        {translate("Daftar ini menyaring nama, kategori, format, tag, dan status versi terbaru.")}
      </p>
    </Panel>
  );
}
