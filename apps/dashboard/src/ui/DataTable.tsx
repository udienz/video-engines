import { useState, type ReactNode } from "react";
import { Input } from "@/components/ui/input";
import { TableBody, TableCell, TableHeader, TableRow } from "@/components/ui/table";
import { useT } from "./i18n";
import { Paged } from "./Paged";
import { SortHead, sortChoices, ViewOptions } from "./tableView";
import { useView, type ViewId } from "./useView";

export interface DataColumn {
  key: string;
  label: string;
  /** A time sorts oldest or newest first rather than A to Z. */
  time?: boolean;
  /** An amount sorts smallest or largest first. Its sort values must be comparable as text with numbers. */
  amount?: boolean;
  /** Buttons rather than data: always shown, and nothing to sort by. */
  action?: boolean;
}

export interface DataRow {
  key: string;
  cells: ReactNode[];
  /** One sortable value per column; together they are what the search looks in. */
  values: string[];
  /** Words on the row that no sort value holds, such as a formatted date. */
  also?: string;
}

function naturalCompare(a: string, b: string): number {
  const left = a.toLowerCase().match(/\d+|\D+/g) ?? [];
  const right = b.toLowerCase().match(/\d+|\D+/g) ?? [];
  for (let index = 0; index < Math.min(left.length, right.length); index += 1) {
    const aPart = left[index];
    const bPart = right[index];
    if (/^\d+$/.test(aPart) && /^\d+$/.test(bPart)) {
      const aNumber = aPart.replace(/^0+(?=\d)/, "");
      const bNumber = bPart.replace(/^0+(?=\d)/, "");
      if (aNumber.length !== bNumber.length) return aNumber.length - bNumber.length;
      if (aNumber !== bNumber) return aNumber < bNumber ? -1 : 1;
    } else {
      const compared = aPart.localeCompare(bPart);
      if (compared !== 0) return compared;
    }
  }
  return left.length - right.length;
}

/**
 * A table whose rows the page already holds, so search, order and paging happen here; order,
 * columns and rows per page are kept on the account like every other list.
 */
export function DataTable({
  id,
  name,
  columns,
  rows,
  first,
  empty,
  short = false,
}: {
  id: ViewId;
  name: string;
  columns: DataColumn[];
  rows: DataRow[];
  /** The order before the account chooses one. */
  first: { key: string; order: "asc" | "desc" };
  empty: string;
  /** For a list of a few rows by design: sorted by its headers, without search and options. */
  short?: boolean;
}) {
  const t = useT();
  const view = useView(id, { pageSize: 25, sorts: columns.filter((column) => !column.action).map((column) => column.key) });
  const [search, setSearch] = useState("");
  const sort = view.sort ?? first.key;
  const order = view.sort ? view.order : first.order;
  const size = view.pageSize ?? 25;
  const at = Math.max(0, columns.findIndex((column) => column.key === sort));
  const needle = search.trim().toLowerCase();
  const found = rows
    .filter((row) => !needle || `${row.values.join(" ")} ${row.also ?? ""}`.toLowerCase().includes(needle))
    .sort((a, b) => naturalCompare(a.values[at], b.values[at]) * (order === "asc" ? 1 : -1));
  const visible = columns.flatMap((column, index) => (view.hidden.has(column.key) ? [] : [index]));
  const headers = { ...view, sort, order };
  return (
    <>
      {!short && (
        <>
          <Input
            type="search"
            className="mb-3"
            value={search}
            aria-label={t("Cari di {name}", { name })}
            placeholder={t("Cari di {name}", { name })}
            onChange={(event) => setSearch(event.target.value)}
          />
          <ViewOptions
            view={view}
            sorts={sortChoices(columns.filter((column) => !column.action))}
            columns={columns.slice(1).flatMap((column): [string, string][] => (column.action ? [] : [[column.key, column.label]]))}
          />
        </>
      )}
      {found.length === 0 ? (
        <p className="empty">{needle ? t("Tidak ada baris yang cocok dengan pencarian ini.") : empty}</p>
      ) : (
        // A new search, order or page size starts again at the first page.
        <Paged key={`${needle}/${sort}/${order}/${size}`} items={found} size={size}>
          {(shown) => (
            <div className="scroll cards-sm" role="region" aria-label={name} tabIndex={0}>
              <table className="w-full text-sm">
                <caption className="visually-hidden">{name}</caption>
                <TableHeader>
                  <TableRow>
                    {visible.map((index) => (
                      <SortHead
                        key={columns[index].key}
                        view={headers}
                        sort={columns[index].action ? undefined : columns[index].key}
                        label={columns[index].label}
                      />
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((row) => (
                    <TableRow key={row.key}>
                      {visible.map((index) => (
                        <TableCell key={columns[index].key} data-label={columns[index].label}>
                          {row.cells[index]}
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </table>
            </div>
          )}
        </Paged>
      )}
    </>
  );
}
