import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId, type FormEvent, type MouseEvent } from "react";
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, unwrap, type Schemas } from "../../api/client";
import { pageNumbers, recent } from "../format";
import { useHashQuery, useResource } from "../hooks";
import {
  ARTIFACT_TYPES,
  EDITORIAL_STATUSES,
  ENGINE_STATUSES,
  POSISI_KEYS,
  SOURCE_KEYS,
  editorialLabel,
  editorialTone,
  artifactLabel,
  engineLabel,
  engineTone,
  posisiLabel,
  posisiTone,
  reasonLabel,
  sourceLabel,
} from "../labels";
import { Icon } from "../icons";
import { translate } from "../i18n";
import { Loaded } from "../parts";
import { InventoryModes } from "./InventarisVideo";

type Item = Schemas["ItemRow"];

/** `short` is for the list, where a long label would wrap inside its pill. */
export function EditorialBadge({ status, short = false }: { status: string | null; short?: boolean }) {
  if (status === null) {
    return (
      <span className="badge plain">
        {short ? translate("Belum dilaporkan") : translate("Belum dilaporkan Video Editorial")}
      </span>
    );
  }
  return <span className={`badge ${editorialTone(status)}`}>{editorialLabel(status)}</span>;
}

export function EngineBadge({ engine, short = false }: { engine: Item["engine"]; short?: boolean }) {
  if (engine === null)
    return (
      <span className="badge plain">
        {short ? translate("Belum diterima") : translate("Belum diterima engine")}
      </span>
    );
  return (
    <>
      <span className={`badge ${engineTone(engine.status)}`}>{engineLabel(engine.status)}</span>
      {engine.reason_code && <small className="block">{reasonLabel(engine.reason_code)}</small>}
    </>
  );
}

export function PosisiBadge({ posisi }: { posisi: string }) {
  return <span className={`badge ${posisiTone(posisi)}`}>{posisiLabel(posisi)}</span>;
}

const SOURCE_ICONS: Record<string, string> = {
  video_editorial: "clapper",
  git_repository: "folder",
  engine: "server",
};

/** Who first saw the package, with a glyph that is also written out beside it. */
export function SourceBadge({ source }: { source: Item["first_seen_by"] }) {
  return (
    <span className="source">
      <Icon name={SOURCE_ICONS[source] ?? "ring"} size={14} />
      {sourceLabel(source)}
    </span>
  );
}

const PAGE_SIZE = 25;

export function PageNav({ page, pages, onChange }: { page: number; pages: number; onChange: (page: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="pages" aria-label={translate("Halaman")}>
      <Button variant="outline" type="button" disabled={page <= 1} onClick={() => onChange(page - 1)}>
        <Icon name="collapse" size={16} />
        <span className="visually-hidden">{translate("Halaman sebelumnya")}</span>
      </Button>
      {pageNumbers(page, pages).map((n, i) =>
        n === "gap" ? (
          <span key={`gap-${i}`} aria-hidden="true">
            …
          </span>
        ) : (
          <Button
            key={n}
            variant={n === page ? "default" : "outline"}
            type="button"
            aria-current={n === page ? "page" : undefined}
            aria-label={translate("Halaman {number}", { number: n })}
            onClick={() => onChange(n)}
          >
            {n}
          </Button>
        ),
      )}
      <Button variant="outline" type="button" disabled={page >= pages} onClick={() => onChange(page + 1)}>
        <Icon name="expand" size={16} />
        <span className="visually-hidden">{translate("Halaman berikutnya")}</span>
      </Button>
    </nav>
  );
}

const itemHref = (item: Item) =>
  `#/inventaris/${encodeURIComponent(item.package_id)}/${encodeURIComponent(item.package_revision)}`;

/** The whole row opens the item; the ID link stays the keyboard and screen-reader way in. */
const openRow = (href: string) => (event: MouseEvent<HTMLElement>) => {
  if ((event.target as HTMLElement).closest("a, button")) return;
  window.location.hash = href;
};

const COLUMNS = ["ID paket", "Revisi", "Judul", "Sumber", "Posisi", "Status editorial", "Status engine", "Terbit", "Diperbarui"];

const pick = <T extends string>(allowed: readonly T[], value: string | null) =>
  allowed.find((candidate) => candidate === value) ?? "";

export function Inventaris() {
  const [query, setQuery] = useHashQuery();
  const editorial = pick(["none", ...EDITORIAL_STATUSES], query.get("editorial_status"));
  const engine = pick(["none", ...ENGINE_STATUSES], query.get("engine_status"));
  const producer = pick(SOURCE_KEYS, query.get("producer"));
  const artifact = pick(ARTIFACT_TYPES, query.get("artifact_type"));
  const posisi = pick(POSISI_KEYS, query.get("posisi"));
  const topic = (query.get("topic_id") ?? "").slice(0, 200);
  const q = query.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(query.get("page") ?? "1", 10) || 1);
  const ids = [useId(), useId(), useId(), useId(), useId(), useId()];
  const filtered = Boolean(editorial || engine || producer || artifact || posisi || topic || q);

  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/inventory", {
            params: {
              query: {
                editorial_status: (editorial || undefined) as never,
                engine_status: (engine || undefined) as never,
                producer: (producer || undefined) as never,
                artifact_type: (artifact || undefined) as never,
                posisi: (posisi || undefined) as never,
                topic_id: topic || undefined,
                q: q || undefined,
                page,
                page_size: PAGE_SIZE,
              },
            },
          }),
        ),
      [editorial, engine, producer, artifact, posisi, topic, q, page],
    ),
  );

  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = new FormData(event.currentTarget).get("q");
    setQuery({ q: typeof text === "string" ? text.trim() : "", page: undefined });
  };

  return (
    <div className="panel inventory">
      <InventoryModes current="paket" />
      <div className="inventory-tools">
        <div className="filter">
          <label htmlFor={ids[4]}>{translate("Posisi")}</label>
          <NativeSelect
            id={ids[4]}
            value={posisi}
            onChange={(e) => setQuery({ posisi: e.target.value, page: undefined })}
          >
            <option value="">{translate("Semua")}</option>
            {POSISI_KEYS.map((value) => (
              <option key={value} value={value}>
                {posisiLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[5]}>{translate("Tahap")}</label>
          <NativeSelect
            id={ids[5]}
            value={artifact}
            onChange={(e) => setQuery({ artifact_type: e.target.value, page: undefined })}
          >
            <option value="">{translate("Semua")}</option>
            {ARTIFACT_TYPES.map((value) => (
              <option key={value} value={value}>
                {artifactLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[0]}>{translate("Status editorial")}</label>
          <NativeSelect
            id={ids[0]}
            value={editorial}
            onChange={(e) => setQuery({ editorial_status: e.target.value, page: undefined })}
          >
            <option value="">{translate("Semua")}</option>
            <option value="none">{translate("Belum dilaporkan")}</option>
            {EDITORIAL_STATUSES.map((value) => (
              <option key={value} value={value}>
                {editorialLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[1]}>{translate("Status engine")}</label>
          <NativeSelect
            id={ids[1]}
            value={engine}
            onChange={(e) => setQuery({ engine_status: e.target.value, page: undefined })}
          >
            <option value="">{translate("Semua")}</option>
            <option value="none">{translate("Belum diterima")}</option>
            {ENGINE_STATUSES.map((value) => (
              <option key={value} value={value}>
                {engineLabel(value)}
              </option>
            ))}
          </NativeSelect>
          <label htmlFor={ids[2]}>{translate("Sumber")}</label>
          <NativeSelect
            id={ids[2]}
            value={producer}
            onChange={(e) => setQuery({ producer: e.target.value, page: undefined })}
          >
            <option value="">{translate("Semua")}</option>
            {SOURCE_KEYS.map((value) => (
              <option key={value} value={value}>
                {sourceLabel(value)}
              </option>
            ))}
          </NativeSelect>
        </div>
        <form className="filter" role="search" onSubmit={search}>
          <label className="visually-hidden" htmlFor={ids[3]}>
            {translate("Cari ID atau judul")}
          </label>
          {/* Keyed by the address, so a back navigation shows the text that is being searched. */}
          <Input
            id={ids[3]}
            key={q}
            name="q"
            type="search"
            defaultValue={q}
            maxLength={200}
            placeholder={translate("Cari ID atau judul...")}
          />
          <Button type="submit" variant="outline">
            {translate("Cari")}
          </Button>
        </form>
      </div>
      {topic && (
        <p className="topic-filter">
          {translate("Topic:")} <strong>{topic}</strong>{" "}
          <Button type="button" variant="outline" onClick={() => setQuery({ topic_id: "", page: undefined })}>
            {translate("Hapus filter Topic")}
          </Button>
        </p>
      )}
      <Loaded resource={list} what={translate("inventaris")}>
        {(result) => {
          const pages = Math.max(1, Math.ceil(result.total / result.page_size));
          const from = result.items.length === 0 ? 0 : (result.page - 1) * result.page_size + 1;
          const to = from === 0 ? 0 : from + result.items.length - 1;
          if (result.items.length === 0) {
            return (
              <>
                <p className="empty">
                  {result.total > 0
                    ? translate("Halaman ini kosong. Daftarnya lebih pendek dari itu.")
                    : filtered
                      ? translate("Tidak ada paket yang cocok dengan filter ini.")
                      : translate(
                          "Belum ada paket. Paket muncul di sini setelah Video Editorial atau repositori mendaftarkannya, atau setelah engine menerima handoff.",
                        )}
                </p>
                {result.total > 0 && <PageNav page={result.page} pages={pages} onChange={(n) => setQuery({ page: String(n) })} />}
              </>
            );
          }
          return (
            <>
              <div className="scroll" role="region" aria-label={translate("Daftar inventaris")} tabIndex={0}>
                <table className="w-full text-sm inventory-table">
                  <caption className="visually-hidden">{translate("Daftar inventaris")}</caption>
                  <TableHeader>
                    <TableRow>
                      {COLUMNS.map((column) => (
                        <TableHead key={column} scope="col">
                          {translate(column)}
                        </TableHead>
                      ))}
                      <TableHead scope="col">
                        <span className="visually-hidden">{translate("Buka detail")}</span>
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {result.items.map((item) => (
                      <TableRow
                        key={`${item.package_id}/${item.package_revision}`}
                        className="inventory-row"
                        onClick={openRow(itemHref(item))}
                      >
                        <TableCell>
                          <a href={itemHref(item)}>{item.package_id}</a>
                          {item.topic_id && item.topic_id !== item.package_id && (
                            <small className="block">{item.topic_id}</small>
                          )}
                        </TableCell>
                        <TableCell>{item.package_revision}</TableCell>
                        <TableCell>
                          {item.title ?? <span className="muted">{translate("Belum ada judul")}</span>}
                          <small className="block">{artifactLabel(item.artifact_type)}</small>
                        </TableCell>
                        <TableCell>
                          <SourceBadge source={item.first_seen_by} />
                        </TableCell>
                        <TableCell>
                          <PosisiBadge posisi={item.posisi} />
                        </TableCell>
                        <TableCell>
                          <EditorialBadge status={item.editorial_status} short />
                        </TableCell>
                        <TableCell>
                          <EngineBadge engine={item.engine} short />
                        </TableCell>
                        <TableCell>{item.published_at ? recent(item.published_at) : translate("Belum terbit")}</TableCell>
                        <TableCell>{recent(item.updated_at)}</TableCell>
                        <TableCell className="row-open">
                          <Icon name="expand" size={18} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </table>
              </div>
              <div className="pager-bar">
                <p>
                  {translate("Menampilkan {from}–{to} dari {total} item", {
                    from,
                    to,
                    total: result.total,
                  })}
                  {result.total_capped && (
                    <>
                      {" "}
                      {translate(
                        "Filter status engine hanya memeriksa paket terbaru, jadi jumlahnya bisa lebih besar.",
                      )}
                    </>
                  )}
                </p>
                <PageNav page={result.page} pages={pages} onChange={(n) => setQuery({ page: String(n) })} />
              </div>
            </>
          );
        }}
      </Loaded>
    </div>
  );
}
