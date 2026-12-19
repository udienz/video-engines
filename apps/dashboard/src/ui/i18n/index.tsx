import { useCallback } from "react";
import { readLocale, useLocale } from "../preferences";
import { en } from "./en";

export type { };

/** Replace `{name}` placeholders with the given values. */
function fill(text: string, params?: Record<string, string | number>): string {
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in params ? String(params[name]) : whole,
  );
}

/**
 * One message in the current language. The key is the Indonesian source string; English reads the
 * catalog and falls back to the source when an entry is still missing (decision K-E3).
 */
export function translate(
  source: string,
  params?: Record<string, string | number>,
  locale: string = readLocale(),
): string {
  const text = locale === "en" ? (en[source] ?? source) : source;
  return fill(text, params);
}

/** For components: re-renders when the account's language changes. */
export function useT() {
  const locale = useLocale();
  return useCallback(
    (source: string, params?: Record<string, string | number>) => translate(source, params, locale),
    [locale],
  );
}
