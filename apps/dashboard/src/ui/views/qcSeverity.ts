import { translate } from "../i18n";

/**
 * How a QC finding decides the verdict (D30). A finding with `passed: false` stops the artifact
 * only when its severity is `failure` or `critical`; `info` and `warning` are reported and never
 * block. A finding without a severity predates the field and keeps the old, blocking meaning.
 */
export function blocks(finding: { passed?: unknown; severity?: unknown }): boolean {
  if (finding.passed !== false) return false;
  const severity = finding.severity ?? "failure";
  return severity === "failure" || severity === "critical";
}

/** The result column: passed, blocked, or the advisory level the finding carries. */
export function verdict(finding: { passed?: unknown; severity?: unknown }): string {
  if (finding.passed) return translate("Lolos");
  return blocks(finding) ? translate("Gagal") : translate("Peringatan");
}
