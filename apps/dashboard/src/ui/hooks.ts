import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

export const POLL_MS = 10_000;

export type Resource<T> = {
  data: T | undefined;
  error: Error | undefined;
  reload: () => void;
};

/**
 * Load data and keep it fresh while the page is visible. Pass a memoized `load`: a new
 * function means other data, so the old data is not shown for it.
 */
export function useResource<T>(load: () => Promise<T>, poll = true): Resource<T> {
  const [state, setState] = useState<{ data?: T; error?: Error; source?: () => Promise<T> }>({});
  const [turn, setTurn] = useState(0);
  const reload = useCallback(() => setTurn((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    load().then(
      (data) => current && setState({ data, source: load }),
      // A failed refresh keeps what was already loaded and says that it failed.
      (error: Error) =>
        current &&
        setState((old) => ({
          data: old.source === load ? old.data : undefined,
          error,
          source: load,
        })),
    );
    return () => {
      current = false;
    };
  }, [load, turn]);

  useEffect(() => {
    if (!poll) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") reload();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [poll, reload]);

  const fresh = state.source === load;
  return {
    data: fresh ? state.data : undefined,
    error: fresh ? state.error : undefined,
    reload,
  };
}

function subscribeToHash(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

/** Splits "#/jobs/1?state=FAILED" into the path segments and the query. */
export function parseHash(hash: string): { path: string[]; query: URLSearchParams } {
  const [path = "", query = ""] = hash.replace(/^#\/?/, "").split(/\?(.*)/s);
  return { path: path.split("/").filter(Boolean), query: new URLSearchParams(query) };
}

/** The route is the URL fragment, so the dashboard works behind any static file server. */
export function useRoute(): string[] {
  const hash = useSyncExternalStore(subscribeToHash, () => window.location.hash);
  return useMemo(() => parseHash(hash).path, [hash]);
}

/**
 * The query of the URL fragment: filters and page cursors live there so a reload, a shared link,
 * and the Back button keep them. `set` changes the given keys; undefined or "" removes one.
 */
export function useHashQuery(): [URLSearchParams, (patch: Record<string, string | undefined>) => void] {
  const hash = useSyncExternalStore(subscribeToHash, () => window.location.hash);
  const query = useMemo(() => parseHash(hash).query, [hash]);
  const set = useCallback((patch: Record<string, string | undefined>) => {
    const { path, query } = parseHash(window.location.hash);
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined || value === "") query.delete(key);
      else query.set(key, value);
    }
    const text = query.toString();
    window.location.hash = `#/${path.join("/")}${text ? `?${text}` : ""}`;
  }, []);
  return [query, set];
}

/**
 * Gives the control that opened something a ref; when `open` turns false again, focus returns to
 * it, so a keyboard user does not start over from the top of the page.
 */
export function useReturnFocus(open: boolean) {
  const trigger = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) trigger.current?.focus();
    wasOpen.current = open;
  }, [open]);
  return trigger;
}

/**
 * A control disabled while its request runs loses the keyboard focus. Call `keep` before the
 * request: afterwards the focus returns to that control, or to `fallback` when it is gone or off.
 */
export function useKeepFocus<T extends HTMLElement>(busy: boolean) {
  const origin = useRef<HTMLElement | null>(null);
  const fallback = useRef<T>(null);
  useEffect(() => {
    const from = origin.current;
    if (busy || !from) return;
    origin.current = null;
    // The person moved somewhere else in the meantime: leave them there.
    if (document.activeElement && document.activeElement !== document.body && document.activeElement !== from) return;
    from.focus();
    if (document.activeElement !== from) fallback.current?.focus();
  }, [busy]);
  const keep = useCallback(() => {
    origin.current = document.activeElement as HTMLElement | null;
  }, []);
  return { keep, fallback };
}
