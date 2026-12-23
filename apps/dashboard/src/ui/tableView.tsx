import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { NativeSelect } from "@/components/ui/native-select";
import { TableHead } from "@/components/ui/table";
import { translate } from "./i18n";
import { Icon } from "./icons";
import type { View } from "./useView";

/** Columns a person may hide, page size and reset. The first column of a table always stays. */
export function ViewOptions({ view, columns = [] }: { view: View; columns?: [string, string][] }) {
  const sizeId = useId();
  const [open, setOpen] = useState(false);
  const sizes = view.defaultPageSize ? view.sizes : [];
  if (!columns.length && !sizes.length && !view.changed) return null;
  return (
    <div className="actions mb-3">
      {columns.length > 0 && (
        <DropdownMenu modal={false} open={open} onOpenChange={setOpen}>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="outline">
              <Icon name="sliders" size={16} /> {translate("Kolom")}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            {columns.map(([key, label]) => (
              <DropdownMenuCheckboxItem
                key={key}
                className="min-h-11"
                checked={!view.hidden.has(key)}
                onCheckedChange={() => view.toggle(key)}
                // Stays open, so several columns can be changed at once.
                onSelect={(event) => event.preventDefault()}
              >
                {label}
              </DropdownMenuCheckboxItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {sizes.length > 0 && (
        <div className="flex items-center gap-2">
          <label htmlFor={sizeId}>{translate("Per halaman")}</label>
          <NativeSelect
            id={sizeId}
            value={view.pageSize}
            onChange={(event) => view.setPageSize(Number(event.target.value))}
          >
            {sizes.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </NativeSelect>
        </div>
      )}
      {view.changed && (
        <Button type="button" variant="outline" onClick={view.reset}>
          <Icon name="undo" size={16} /> {translate("Atur ulang tampilan")}
        </Button>
      )}
      {view.failed && (
        <p className="m-0 text-warn font-bold" role="status">
          {translate("Tampilan ini tidak bisa disimpan ke akun Anda.")}
        </p>
      )}
    </div>
  );
}

/** A column header that sorts the whole list on the server, not only the page on screen. */
export function SortHead({ view, sort, label }: { view: View; sort?: string; label: string }) {
  if (!sort) return <TableHead scope="col">{label}</TableHead>;
  const active = view.sort === sort;
  return (
    <TableHead scope="col" aria-sort={active ? (view.order === "asc" ? "ascending" : "descending") : undefined}>
      <button type="button" className="inline-flex min-h-11 items-center gap-1 font-bold" onClick={() => view.sortBy(sort)}>
        {label}
        {/* Drawn by CSS, so the header's text stays the column name. */}
        <span
          aria-hidden="true"
          className={active ? (view.order === "asc" ? "after:content-['▲']" : "after:content-['▼']") : "after:content-['↕']"}
        />
      </button>
    </TableHead>
  );
}
