import { useEffect, useSyncExternalStore } from "react";

export const THEMES = ["auto", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];
/** "auto" follows the device, and is what a browser that never chose shows. */
export const DEFAULT_THEME: Theme = "auto";
/** The browser copy, read before the first paint. The account keeps the choice too (shellPrefs). */
export const THEME_KEY = "ve.theme";
const CHANGED = "ve:theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

export const isTheme = (value: unknown): value is Theme =>
  typeof value === "string" && (THEMES as readonly string[]).includes(value);

/** Whether the page is light now. Keep it in step with public/theme.js. */
export const isLight = (theme: Theme, deviceIsDark: boolean) =>
  theme === "light" || (theme === "auto" && !deviceIsDark);

export function readTheme(): Theme {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return isTheme(value) ? value : DEFAULT_THEME;
  } catch {
    return DEFAULT_THEME;
  }
}

/** Without a way to ask, the device counts as dark: the base theme, as in public/theme.js. */
const deviceIsDark = () =>
  typeof window.matchMedia !== "function" || window.matchMedia(DARK_QUERY).matches;

/** Choose a theme: shown at once and kept in this browser. */
export function applyTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Storage is blocked: the choice lasts until the page reloads.
  }
  document.documentElement.classList.toggle("light", isLight(theme, deviceIsDark()));
  window.dispatchEvent(new Event(CHANGED));
}

function subscribe(onChange: () => void) {
  const device = typeof window.matchMedia === "function" ? window.matchMedia(DARK_QUERY) : null;
  window.addEventListener(CHANGED, onChange);
  window.addEventListener("storage", onChange);
  device?.addEventListener("change", onChange);
  return () => {
    window.removeEventListener(CHANGED, onChange);
    window.removeEventListener("storage", onChange);
    device?.removeEventListener("change", onChange);
  };
}

/** The chosen theme, and whether the page is light now. "auto" follows the device while open. */
export function useTheme(): { theme: Theme; light: boolean } {
  const theme = useSyncExternalStore(subscribe, readTheme, () => DEFAULT_THEME);
  const dark = useSyncExternalStore(subscribe, deviceIsDark, () => true);
  const light = isLight(theme, dark);
  useEffect(() => {
    document.documentElement.classList.toggle("light", light);
  }, [light]);
  return { theme, light };
}
