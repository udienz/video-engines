import { useState, type ReactNode } from "react";
import { translate } from "./i18n";
import { PageNav } from "./PageNav";

const PAGE_SIZE = 25;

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
  const shown = items.slice(from, from + size);
  return (
    <>
      {children(shown)}
      {pages > 1 && (
        <div className="pager-bar">
          <p>
            {translate("Menampilkan {from}–{to} dari {total} baris", {
              from: from + 1,
              to: from + shown.length,
              total: items.length,
            })}
          </p>
          <PageNav page={page} pages={pages} onChange={setPage} />
        </div>
      )}
    </>
  );
}
