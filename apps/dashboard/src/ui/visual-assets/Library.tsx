import { useCallback, useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { translate } from "../i18n";
import { Paged } from "../Paged";
import { Failure, Pager, Panel } from "../parts";
import { when } from "../format";
import {
  artifactUrl,
  dimensionLabel,
  formatLabel,
  inLocale,
  scienceLabel,
  useOnce,
  versionStatusLabel,
  versionTone,
  type Asset,
  type ScienceTemplate,
  type Status,
} from "./api";
import { Refresh, VaBadge } from "./parts";

/** One asset card: its still when there is one, and what state its newest version is in. */
function Card({ asset }: { asset: Asset }) {
  const name = asset.names ? inLocale(asset.names) : asset.name;
  const thumb = asset.thumbnail_artifact_id ? artifactUrl(asset.thumbnail_artifact_id) : undefined;
  return (
    <li className="va-card">
      <a
        href={`#/visual-assets/assets/${asset.id}`}
        className="va-thumb"
        aria-label={translate("Buka {name}", { name })}
      >
        {thumb ? (
          <img src={thumb} alt={translate("Pratinjau {name}", { name })} loading="lazy" />
        ) : (
          <span>{translate("Belum ada pratinjau")}</span>
        )}
      </a>
      <div className="va-card-body">
        <h3>
          <a href={`#/visual-assets/assets/${asset.id}`}>{name}</a>
        </h3>
        <p className="muted m-0">
          {[
            asset.kind ? scienceLabel(asset.kind) : asset.category,
            asset.dimension && dimensionLabel(asset.dimension),
            (asset.formats ?? []).map(formatLabel).join(", ") || translate("format belum ada"),
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {asset.license_id && (
          <p className="muted m-0">{translate("Lisensi: {license}", { license: asset.license_id })}</p>
        )}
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

/** Whether a template answers the same words and filters the asset list was asked for. */
function answers(template: ScienceTemplate, q: string, domain: string, dimension: string) {
  const words = [template.id, template.title.id, template.title.en, template.domain, ...template.keywords]
    .join(" ")
    .toLowerCase();
  return (
    q.toLowerCase().split(/\s+/).every((word) => words.includes(word)) &&
    (!domain || template.domain === domain) &&
    (!dimension || template.dimensions.includes(dimension))
  );
}

function Templates({ templates }: { templates: ScienceTemplate[] }) {
  return (
    <Panel
      icon="layers"
      title={translate("Template adegan ilmiah")}
      note={translate(
        "{count} template cocok. Studio memilihnya sendiri saat naskah membahas topiknya; untuk memintanya, sebut namanya di arahan video.",
        { count: templates.length },
      )}
    >
      <Paged items={templates} size={12}>
        {(shown) => (
          <ul className="va-grid">
            {shown.map((template) => (
              <li key={template.id} className="va-card">
                <div className="va-thumb">
                  <img
                    src={`/science-templates/${template.id}.webp`}
                    alt={translate("Pratinjau {name}", { name: inLocale(template.title) })}
                    loading="lazy"
                  />
                </div>
                <div className="va-card-body">
                  <h3>{inLocale(template.title)}</h3>
                  <p className="muted">
                    {scienceLabel(template.domain)} · {template.dimensions.map(dimensionLabel).join(", ")} ·{" "}
                    {scienceLabel(template.accuracy)}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Paged>
    </Panel>
  );
}

export function Library({ status }: { status: Status | undefined }) {
  const [query, setQuery] = useHashQuery();
  const q = query.get("q") ?? "";
  const view = useView("visual_assets", {
    filters: ["status", "category", "domain", "dimension", "kind"],
    sorts: ["name", "category", "status", "versions", "created", "updated"],
  });
  const { category, status: state, domain, dimension, kind } = view.filters;
  const { sort, order } = view;
  const formatChoice = query.get("format") ?? "";
  const tag = query.get("tag") ?? "";
  const cursor = query.get("cursor") ?? undefined;
  const searchId = useId();
  const nextId = useId();

  const choices = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/choices")), []),
  );
  // Only templates are layered (2.5D); no registered file is.
  const layered = dimension === "2.5d";
  const templates =
    category || formatChoice || state || tag || kind
      ? []
      : (choices.data?.templates ?? []).filter((item) => answers(item, q, domain, dimension));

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
                domain: domain || undefined,
                dimension: (dimension || undefined) as "2d" | undefined,
                kind: kind || undefined,
                cursor: cursor || undefined,
                limit: 24,
                sort: sort as "name",
                order,
              },
            },
          }),
        ),
      [q, category, formatChoice, state, tag, domain, dimension, kind, cursor, sort, order],
  );
  const assets = useOnce(useWhenReady(view.ready && !layered, load));

  return (
    <div className="grid gap-3">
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
            placeholder={translate("Cari nama, topik, atau tag")}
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
          {(
            [
              ["domain", translate("Bidang"), translate("Semua bidang"), choices.data?.domains, scienceLabel],
              ["dimension", translate("Dimensi"), translate("Semua dimensi"), ["2d", "2.5d", "3d"], dimensionLabel],
              ["kind", translate("Jenis"), translate("Semua jenis"), choices.data?.kinds, scienceLabel],
            ] as const
          ).map(([key, label, all, values, text]) => (
            <div key={key} className="min-w-0">
              <NativeSelect
                aria-label={label}
                value={view.filters[key]}
                onChange={(event) => view.setFilters({ [key]: event.target.value })}
              >
                <option value="">{all}</option>
                {[...new Set([...(values ?? []), view.filters[key]])].filter(Boolean).map((value) => (
                  <option key={value} value={value}>
                    {text(value ?? "")}
                  </option>
                ))}
              </NativeSelect>
            </div>
          ))}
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

        {layered && (
          <p className="empty">{translate("Aset 2,5D digambar dari template adegan di bawah, bukan dari berkas.")}</p>
        )}
        {choices.error && <Failure error={choices.error} onRetry={choices.reload} />}
        {!layered && assets.error && <Failure error={assets.error} onRetry={assets.reload} />}
        {!layered && assets.data && assets.data.items.length === 0 && (
          <p className="empty">
            {translate("Tidak ada aset yang cocok. Ubah filter, atau")}{" "}
            <a href="#/visual-assets/import">{translate("impor aset baru")}</a>.
          </p>
        )}
        {!layered && assets.data && assets.data.items.length > 0 && (
          <ul className="va-grid">
            {assets.data.items.map((asset) => (
              <Card key={asset.id} asset={asset} />
            ))}
          </ul>
        )}
        {!layered && assets.data && (
          <Pager
            cursor={cursor}
            next={assets.data.next_cursor ?? null}
            onChange={(next) => setQuery({ cursor: next })}
          />
        )}
        {!layered && !assets.data && !assets.error && (
          <p className="loading" role="status">
            {translate("Memuat aset…")}
          </p>
        )}
        <p className="muted">
          {translate("Pencarian membaca nama, deskripsi, kategori, dan tag dalam bahasa Indonesia dan Inggris.")}
        </p>
      </Panel>
      {templates.length > 0 && <Templates templates={templates} />}
    </div>
  );
}
