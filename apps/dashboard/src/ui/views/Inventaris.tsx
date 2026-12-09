import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useId, type FormEvent } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { recent } from "../format";
import { useHashQuery, useResource } from "../hooks";
import {
  EDITORIAL_STATUSES,
  ENGINE_STATUSES,
  SOURCE_KEYS,
  editorialLabel,
  editorialTone,
  engineLabel,
  engineTone,
  reasonLabel,
  sourceLabel,
} from "../labels";
import { Loaded, Pager, Panel, Table } from "../parts";

type Item = Schemas["ItemRow"];

export function EditorialBadge({ status }: { status: string | null }) {
  if (status === null) return <span className="badge plain">Belum dilaporkan Video Editorial</span>;
  return <span className={`badge ${editorialTone(status)}`}>{editorialLabel(status)}</span>;
}

export function EngineBadge({ engine }: { engine: Item["engine"] }) {
  if (engine === null) return <span className="badge plain">Belum diterima engine</span>;
  return (
    <>
      <span className={`badge ${engineTone(engine.status)}`}>{engineLabel(engine.status)}</span>
      {engine.reason_code && <small className="block">{reasonLabel(engine.reason_code)}</small>}
    </>
  );
}

const pick = <T extends string>(allowed: readonly T[], value: string | null) =>
  allowed.find((candidate) => candidate === value) ?? "";

export function Inventaris() {
  const [query, setQuery] = useHashQuery();
  const editorial = pick(["none", ...EDITORIAL_STATUSES], query.get("editorial_status"));
  const engine = pick(["none", ...ENGINE_STATUSES], query.get("engine_status"));
  const producer = pick(SOURCE_KEYS, query.get("producer"));
  const q = query.get("q") ?? "";
  const before = query.get("before") ?? undefined;
  const ids = [useId(), useId(), useId(), useId()];
  const filtered = Boolean(editorial || engine || producer || q);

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
                q: q || undefined,
                before,
              },
            },
          }),
        ),
      [editorial, engine, producer, q, before],
    ),
  );

  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = new FormData(event.currentTarget).get("q");
    setQuery({ q: typeof text === "string" ? text.trim() : "", before: undefined });
  };

  return (
    <Panel
      icon="inbox"
      title="Inventaris paket"
      note="Semua paket dari Video Editorial, repositori, dan engine. Hanya untuk dibaca."
    >
      <div className="filter">
        <label htmlFor={ids[0]}>Status editorial</label>
        <NativeSelect
          id={ids[0]}
          value={editorial}
          onChange={(e) => setQuery({ editorial_status: e.target.value, before: undefined })}
        >
          <option value="">Semua</option>
          <option value="none">Belum dilaporkan</option>
          {EDITORIAL_STATUSES.map((value) => (
            <option key={value} value={value}>
              {editorialLabel(value)}
            </option>
          ))}
        </NativeSelect>
        <label htmlFor={ids[1]}>Status engine</label>
        <NativeSelect
          id={ids[1]}
          value={engine}
          onChange={(e) => setQuery({ engine_status: e.target.value, before: undefined })}
        >
          <option value="">Semua</option>
          <option value="none">Belum diterima</option>
          {ENGINE_STATUSES.map((value) => (
            <option key={value} value={value}>
              {engineLabel(value)}
            </option>
          ))}
        </NativeSelect>
        <label htmlFor={ids[2]}>Sumber</label>
        <NativeSelect
          id={ids[2]}
          value={producer}
          onChange={(e) => setQuery({ producer: e.target.value, before: undefined })}
        >
          <option value="">Semua</option>
          {SOURCE_KEYS.map((value) => (
            <option key={value} value={value}>
              {sourceLabel(value)}
            </option>
          ))}
        </NativeSelect>
      </div>
      <form className="filter" role="search" onSubmit={search}>
        <label htmlFor={ids[3]}>Cari ID atau judul</label>
        {/* Keyed by the address, so a back navigation shows the text that is being searched. */}
        <Input id={ids[3]} key={q} name="q" type="search" defaultValue={q} maxLength={200} />
        <Button type="submit" variant="outline">
          Cari
        </Button>
      </form>
      <Loaded resource={list} what="inventaris">
        {(page) => (
          <>
            <Table
              caption="Daftar inventaris"
              columns={["ID", "Revisi", "Status editorial", "Status engine", "Tanggal terbit", "Sumber"]}
              empty={
                filtered
                  ? "Tidak ada paket yang cocok dengan filter ini."
                  : "Belum ada paket. Paket muncul di sini setelah Video Editorial atau repositori mendaftarkannya, atau setelah engine menerima handoff."
              }
              rows={page.items.map((item) => ({
                key: `${item.package_id}/${item.package_revision}`,
                cells: [
                  <a
                    key="id"
                    href={`#/inventaris/${encodeURIComponent(item.package_id)}/${encodeURIComponent(item.package_revision)}`}
                  >
                    {item.package_id}
                  </a>,
                  item.package_revision,
                  <EditorialBadge key="editorial" status={item.editorial_status} />,
                  <EngineBadge key="engine" engine={item.engine} />,
                  item.published_at ? recent(item.published_at) : "Belum terbit",
                  sourceLabel(item.first_seen_by),
                ],
              }))}
            />
            <Pager cursor={before} next={page.next} onChange={(cursor) => setQuery({ before: cursor })} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
