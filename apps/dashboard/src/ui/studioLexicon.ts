import { translate } from "./i18n";

export type Entry = { from: string; to: string; case: boolean };

/** One line per word: `kata = ucapan`; a leading `=` after the sign marks a case-sensitive match. */
export const toLines = (entries: Entry[]) => entries.map((e) => `${e.from} ${e.case ? "==" : "="} ${e.to}`).join("\n");

export function parseLines(text: string): { entries: Entry[]; error?: string } {
  const entries: Entry[] = [];
  const lines = text.split("\n");
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line) continue;
    const match = /^(.+?)\s*(==|=)\s*(.+)$/.exec(line);
    if (!match) return { entries, error: translate("Baris {line}: tulis \"kata = ucapan\".", { line: index + 1 }) };
    entries.push({ from: match[1].trim(), to: match[3].trim(), case: match[2] === "==" });
  }
  return { entries };
}
