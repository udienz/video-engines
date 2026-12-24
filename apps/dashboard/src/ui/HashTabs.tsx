import { useId, type KeyboardEvent, type ReactNode } from "react";
import { useHashQuery } from "./hooks";

export interface HashTab {
  key: string;
  label: string;
  /** How many rows wait in the tab; left out while unknown. */
  count?: number;
}

/** The open tab of a page, kept in the address as `?tab=` so a link or a reload returns to it. */
export function useHashTab<T extends HashTab>(tabs: readonly T[], fallback: T): T {
  const [query] = useHashQuery();
  return tabs.find((tab) => tab.key === query.get("tab")) ?? fallback;
}

/** The tabs of a page that would otherwise stack its tables. Only the open one is rendered. */
export function HashTabs({ label, tabs, open, children }: { label: string; tabs: HashTab[]; open: string; children: ReactNode }) {
  const base = useId();
  const [, setQuery] = useHashQuery();
  // Every tab starts at its own first page.
  const show = (key: string) => setQuery({ tab: key, page: undefined });
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = tabs[(index + step + tabs.length) % tabs.length].key;
    show(next);
    document.getElementById(`${base}-${next}`)?.focus();
  };
  return (
    <section className="panel tabs page-tabs">
      <div role="tablist" aria-label={label}>
        {tabs.map((tab, index) => (
          <button
            key={tab.key}
            id={`${base}-${tab.key}`}
            type="button"
            role="tab"
            aria-selected={tab.key === open}
            aria-controls={`${base}-panel`}
            tabIndex={tab.key === open ? 0 : -1}
            onClick={() => show(tab.key)}
            onKeyDown={(event) => move(event, index)}
          >
            {tab.label}
            {tab.count !== undefined && <> <span className="badge plain">{tab.count}</span></>}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${base}-panel`} aria-labelledby={`${base}-${open}`}>
        {children}
      </div>
    </section>
  );
}
