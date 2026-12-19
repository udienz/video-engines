import { useSyncExternalStore } from "react";

/**
 * The dashboard language of the signed-in account (decision K-E3). It is stored by the API on
 * the account, not in this browser, so another browser or device reads the same choice. The
 * value only changes date and number formatting today; the English and Indonesian catalogs of
 * E3-02 read the same store when they land.
 */
export const DEFAULT_LOCALE = "en";

let locale = DEFAULT_LOCALE;
const listeners = new Set<() => void>();

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export const readLocale = () => locale;

export function setLocale(next: string): void {
  if (next === locale) return;
  locale = next;
  for (const listener of listeners) listener();
}

/** An `Intl` tag for the current language; anything unknown falls back to the default. */
export const intlLocale = () => (readLocale() === "en" ? "en-GB" : "id-ID");

export const useLocale = () => useSyncExternalStore(subscribe, readLocale, () => DEFAULT_LOCALE);
