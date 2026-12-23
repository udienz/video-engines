import { useState, type ReactNode } from "react";
import { Input } from "@/components/ui/input";
import { TableBody, TableCell, TableHeader, TableRow } from "@/components/ui/table";
import { useT } from "../i18n";
import { Paged } from "../Paged";
import { SortHead, ViewOptions } from "../tableView";
import { useView } from "../useView";

export interface CalendarColumn {
  key: string;
  label: string;
  /** A time sorts oldest or newest first rather than A to Z. */
  time?: boolean;
}

export interface CalendarRow {
  key: string;
  cells: ReactNode[];
  /** One sortable value per column; together they are what the search looks in. */
  values: string[];
  /** Words on the row that no sort value holds, such as a formatted date. */
  also?: string;
}

/**
 * One tab of the calendar. The page holds the whole period, so search, order and paging happen
 * here; order, columns and rows per page are kept on the account like every other list.
 */
export function CalendarTable({
  id,
  name,
  columns,
  rows,
  first,
  empty,
}: {
  id: "calendar_events" | "calendar_schedules" | "calendar_fired" | "calendar_manual" | "calendar_publications";
  name: string;
  columns: CalendarColumn[];
  rows: CalendarRow[];
  /** The order before the account chooses one. */
  first: { key: string; order: "asc" | "desc" };
  empty: string;
}) {
  const t = useT();
  const view = useView(id, { pageSize: 25, sorts: columns.map((column) => column.key) });
  const [search, setSearch] = useState("");
  const sort = view.sort ?? first.key;
  const order = view.sort ? view.order : first.order;
  const size = view.pageSize ?? 25;
  const at = Math.max(0, columns.findIndex((column) => column.key === sort));
  const needle = search.trim().toLowerCase();
  const found = rows
    .filter((row) => !needle || `${row.values.join(" ")} ${row.also ?? ""}`.toLowerCase().includes(needle))
    .sort((a, b) => a.values[at].localeCompare(b.values[at], undefined, { numeric: true }) * (order === "asc" ? 1 : -1));
  const visible = columns.flatMap((column, index) => (view.hidden.has(column.key) ? [] : [index]));
  const headers = { ...view, sort, order };
  const sorts = columns.flatMap((column): [string, string][] => [
    [`${column.key}:asc`, t(column.time ? "{name} (terlama)" : "{name} A–Z", { name: column.label })],
    [`${column.key}:desc`, t(column.time ? "{name} (terbaru)" : "{name} Z–A", { name: column.label })],
  ]);
  return (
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
        sorts={sorts}
        columns={columns.slice(1).map((column): [string, string] => [column.key, column.label])}
      />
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
                        sort={columns[index].key}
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
