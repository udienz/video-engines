import { useCallback, useEffect, useSyncExternalStore } from "react";
import { api, unwrap, type Schemas } from "../api/client";
import { parseHash, useHashQuery } from "./hooks";

/**
 * How the signed-in account wants each list: hidden columns, page size, sort and dropdown
 * filters. The API keeps it on the account, so another device shows the same view. A list works
 * with its defaults when nothing is stored or the store cannot be read.
 */
type Settings = Partial<Schemas["ViewSettings"]>;
export type ViewId =
  | "studio_videos"
  | "inventory"
  | "inventory_videos"
  | "demands"
  | "jobs"
  | "artifacts"
  | "visual_assets"
  | "visual_queue"
  | "calendar_events"
  | "calendar_schedules"
  | "calendar_fired"
  | "calendar_manual"
  | "calendar_publications"
  | "studio_held"
  | "studio_production"
  | "studio_cost_days"
  | "studio_cost_presets"
  | "studio_cost_usual";

type Store = { views: Record<string, Settings>; sizes: number[]; failed: boolean };
let store: Store | undefined;
let loading = false;
let turn = 0;
let queue: Promise<unknown> = Promise.resolve();
const listeners = new Set<() => void>();

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
const read = () => store;
function publish(next: Store | undefined) {
  store = next;
  for (const listener of listeners) listener();
}

function load() {
  if (store || loading) return;
  loading = true;
  const mine = turn;
  unwrap(api.GET("/v1/owner/views")).then(
    (reply) => {
      if (mine !== turn) return;
      loading = false;
      publish({ views: reply.views, sizes: reply.page_sizes, failed: false });
    },
    () => {
      if (mine !== turn) return;
      loading = false;
      publish({ views: {}, sizes: [], failed: false });
    },
  );
}

/** Another account must not see these: called when the session changes. */
export function resetViews() {
  turn += 1;
  loading = false;
  publish(undefined);
}

function save(view: ViewId, settings: Settings) {
  if (!store) return;
  publish({ ...store, views: { ...store.views, [view]: settings }, failed: false });
  const mine = turn;
  // One after the other, so the last choice is the one that stays.
  queue = queue.then(() => {
    // Not sent once the account is gone: it would be saved under whoever signed in next.
    if (mine !== turn) return;
    return unwrap(
      api.PUT("/v1/owner/views/{view}", {
        params: { path: { view } },
        body: { order: "desc", hidden_columns: [], filters: {}, ...settings },
      }),
    ).catch(() => {
      if (mine === turn && store) publish({ ...store, failed: true });
    });
  });
}

export type View = ReturnType<typeof useView>;

export function useView(
  id: ViewId,
  {
    filters: keys = [],
    pageSize: fallback,
    sorts = [],
    extra = [],
  }: {
    /** The dropdown filters that are remembered, by their name in the address. */
    filters?: string[];
    pageSize?: number;
    sorts?: string[];
    /** Other names that make a link specific, so the remembered filters stay out of it. */
    extra?: string[];
  },
) {
  const current = useSyncExternalStore(subscribe, read);
  useEffect(load, [current]);
  const [query, setQuery] = useHashQuery();
  const settings: Settings = current?.views[id] ?? {};
  // A link that names a filter shows what it says; otherwise the remembered filters apply.
  const chosen = (from: URLSearchParams) => {
    const explicit = [...keys, ...extra].some((key) => from.has(key));
    return Object.fromEntries(
      keys.map((key) => [key, explicit ? (from.get(key) ?? "") : (settings.filters?.[key] ?? "")]),
    );
  };
  const filters = chosen(query);
  const sort = sorts.includes(settings.sort ?? "") ? (settings.sort as string) : undefined;
  const pageSize = current?.sizes.includes(settings.page_size ?? 0) ? settings.page_size! : fallback;
  const first = { page: undefined, before: undefined, cursor: undefined };

  return {
    ready: current !== undefined,
    filters,
    sort,
    order: sort ? (settings.order ?? "desc") : undefined,
    pageSize,
    defaultPageSize: fallback,
    sizes: current?.sizes ?? [],
    hidden: new Set(settings.hidden_columns ?? []),
    failed: current?.failed ?? false,
    changed:
      Boolean(sort) ||
      Boolean(settings.hidden_columns?.length) ||
      Boolean(settings.page_size) ||
      Object.values(filters).some(Boolean),
    setFilters(patch: Record<string, string>) {
      // The address, not the last render: a filter set just before this one must stay.
      const next = { ...chosen(parseHash(window.location.hash).query), ...patch };
      const kept = Object.fromEntries(Object.entries(next).filter(([, value]) => value));
      save(id, { ...settings, filters: kept });
      setQuery({ ...next, ...first });
    },
    sortBy(key: string) {
      const order = sort === key && settings.order === "asc" ? "desc" : "asc";
      save(id, { ...settings, sort: key, order });
      setQuery(first);
    },
    /** From a dropdown, for a list without column headers. Empty brings the default order back. */
    setSort(value: string) {
      const [key, order] = value.split(":");
      save(id, { ...settings, sort: key || null, order: order === "asc" ? "asc" : "desc" });
      setQuery(first);
    },
    toggle(column: string) {
      const hidden = new Set(settings.hidden_columns ?? []);
      if (!hidden.delete(column)) hidden.add(column);
      save(id, { ...settings, hidden_columns: [...hidden] });
    },
    setPageSize(size: number) {
      save(id, { ...settings, page_size: size === fallback ? null : (size as 25 | 50 | 100) });
      setQuery(first);
    },
    reset() {
      save(id, {});
      setQuery({ ...Object.fromEntries(keys.map((key) => [key, undefined])), ...first });
    },
  };
}

/** A load that waits for the stored view, so a list is not fetched once with the defaults. */
export function useWhenReady<T>(ready: boolean, load: () => Promise<T>): () => Promise<T> {
  return useCallback(() => (ready ? load() : new Promise<T>(() => {})), [ready, load]);
}
