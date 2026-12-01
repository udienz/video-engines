import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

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

/** The route is the URL fragment, so the dashboard works behind any static file server. */
export function useRoute(): string[] {
  const hash = useSyncExternalStore(subscribeToHash, () => window.location.hash);
  return hash.replace(/^#\/?/, "").split("/").filter(Boolean);
}
