import { translate } from "./i18n";
import { intlLocale } from "./preferences";

// A colon, as on a clock face; the locale's own separator is a dot.
const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
// Built per locale and kept, so a language change costs one formatter, not one per cell.
const zones = new Map<string, Intl.DateTimeFormat>();

const timeZone = (date: Date) => {
  const tag = intlLocale();
  let zone = zones.get(tag);
  if (!zone) {
    zone = new Intl.DateTimeFormat(tag, { timeZoneName: "short" });
    zones.set(tag, zone);
  }
  return zone.formatToParts(date).find((part) => part.type === "timeZoneName")?.value ?? "";
};

/** "Hari ini, 09.42 WIB", "Kemarin, …", or the date. `now` is injectable for tests. */
export function recent(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return translate("Belum ada");
  const date = new Date(value);
  const days = Math.round(
    (new Date(now).setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86_400_000,
  );
  const day =
    days === 0
      ? translate("Hari ini")
      : days === 1
        ? translate("Kemarin")
        : date.toLocaleDateString(intlLocale(), { day: "numeric", month: "short", year: "numeric" });
  return `${day}, ${clock.format(date)} ${timeZone(date)}`;
}

export const timeOfDay = (value: string) => clock.format(new Date(value));

const wibClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Jakarta",
  hour: "2-digit",
  minute: "2-digit",
});

/** A moment on the Jakarta clock, the time the owner publishes by. */
export const wib = (value: string | null | undefined): string =>
  value ? `${wibClock.format(new Date(value)).replace(":", ".")} WIB` : "";

export function when(value: string | null | undefined): string {
  if (!value) return translate("Belum ada");
  return new Date(value).toLocaleString(intlLocale(), { dateStyle: "medium", timeStyle: "medium" });
}

/** How long before `now` (the server's clock) something happened. */
export function age(value: string | null | undefined, now: string): string {
  if (!value) return translate("Belum ada");
  const seconds = Math.max(0, Math.round((Date.parse(now) - Date.parse(value)) / 1000));
  if (seconds < 120) return translate("{seconds}\u00a0dtk lalu", { seconds });
  if (seconds < 7200) return translate("{minutes}\u00a0mnt lalu", { minutes: Math.round(seconds / 60) });
  return translate("{hours}\u00a0jam lalu", { hours: Math.round(seconds / 3600) });
}

export function size(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return translate("Tidak diketahui");
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  const text = value.toLocaleString(intlLocale(), { maximumFractionDigits: unit === 0 ? 0 : 1 });
  // A non-breaking space keeps the number and its unit on one line.
  return `${text}\u00a0${units[unit]}`;
}

export function aspect(width: number | null, height: number | null): string {
  if (!width || !height) return translate("Mengikuti sumber");
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b));
  const divisor = gcd(width, height);
  const [x, y] = [width / divisor, height / divisor];
  return x <= 32 && y <= 32 ? `${x}:${y}` : `${width} × ${height}`;
}

export function duration(seconds: number | null | undefined): string | null {
  if (!seconds) return null;
  const whole = Math.round(seconds);
  return `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
}

/** How long something has lasted, in its largest whole unit: "12 mnt", "3 jam", "2 hr". */
export function elapsed(seconds: number): string {
  const [value, unit] =
    seconds < 3600 ? [seconds / 60, "minute"] : seconds < 86_400 ? [seconds / 3600, "hour"] : [seconds / 86_400, "day"];
  return new Intl.NumberFormat(intlLocale(), { style: "unit", unit, unitDisplay: "short" }).format(Math.floor(value));
}

export const short = (id: string) => id.slice(0, 8);

const letter = (word: string) => Array.from(word)[0]?.toLocaleUpperCase(intlLocale()) ?? "";

/** The first letters of the first and last word of a name, for the avatar. */
export function initials(name: string): string {
  const words = name.split(/\s+/).filter(Boolean);
  if (words.length === 0) return "";
  return letter(words[0]) + (words.length > 1 ? letter(words[words.length - 1]) : "");
}

/** Page numbers to show: the first, the last, and two on each side of the current one. */
export function pageNumbers(page: number, pages: number): (number | "gap")[] {
  const wanted = new Set([1, pages, page - 2, page - 1, page, page + 1, page + 2]);
  const shown = [...wanted].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
  return shown.flatMap((n, i) => (i > 0 && n - shown[i - 1] > 1 ? ["gap" as const, n] : [n]));
}

/** Dollars with cents, for the cost ledger. */
/** A whole number with the separators of the account's language. */
export const count = (value: number) => new Intl.NumberFormat(intlLocale()).format(value);

export const dollars = (value: number) => `$${value.toFixed(2)}`;

export const millionTokens = (tokens: number) =>
  translate("{n} juta token", { n: (tokens / 1_000_000).toLocaleString(intlLocale(), { maximumFractionDigits: 1 }) });

/** Whole rupiah, for the estimate from tokens. */
export const rupiah = (value: number) => `Rp${count(Math.round(value))}`;
