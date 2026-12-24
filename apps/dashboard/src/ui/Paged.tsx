import { useState, type ReactNode } from "react";
import { translate } from "./i18n";
import { PageNav } from "./PageNav";

const PAGE_SIZE = 25;

/** Which rows are on screen and the way to the others, for a list paged here or by the server. */
export function PagerBar({ page, size, total, onChange }: { page: number; size: number; total: number; onChange: (page: number) => void }) {
  const pages = Math.ceil(total / size);
  if (pages <= 1) return null;
  return (
    <div className="pager-bar">
      <p>
        {translate("Menampilkan {from}–{to} dari {total} baris", {
          from: Math.min(total, (page - 1) * size + 1),
          to: Math.min(total, page * size),
          total,
        })}
      </p>
      <PageNav page={page} pages={pages} onChange={onChange} />
    </div>
  );
}

/**
 * Pages rows the page already holds. A list the server pages has its own pager and does not use
 * this. A shorter list (a filter, another period) lands on its last page, never an empty one.
 */
export function Paged<T>({
  items,
  size = PAGE_SIZE,
  children,
}: {
  items: T[];
  size?: number;
  children: (shown: T[]) => ReactNode;
}) {
  const [chosen, setPage] = useState(1);
  const pages = Math.max(1, Math.ceil(items.length / size));
  const page = Math.min(chosen, pages);
  const from = (page - 1) * size;
  return (
    <>
      {children(items.slice(from, from + size))}
      <PagerBar page={page} size={size} total={items.length} onChange={setPage} />
    </>
  );
}
