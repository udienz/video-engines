import { useCallback, useSyncExternalStore } from "react";

/** Phones get a drawer, tablets a folded sidebar, wider screens an open one. */
export const PHONE = "(max-width: 767.98px)";
export const BELOW_DESKTOP = "(max-width: 1279.98px)";

const canAsk = () => typeof window.matchMedia === "function";

/** Whether the screen matches now. Without a way to ask, nothing matches: a wide screen. */
export function useMedia(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      const media = canAsk() ? window.matchMedia(query) : null;
      media?.addEventListener("change", onChange);
      return () => media?.removeEventListener("change", onChange);
    },
    [query],
  );
  return useSyncExternalStore(subscribe, () => canAsk() && window.matchMedia(query).matches);
}
