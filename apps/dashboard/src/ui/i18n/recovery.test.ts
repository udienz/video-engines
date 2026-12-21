/**
 * Readiness recovery is the sentence an owner acts on, so it must exist in both languages.
 *
 * The API returns a stable `kind`, the exact requirement `name` and a finding `code`; the
 * dashboard owns the words. The default language is English, where `translate()` falls back to
 * the Indonesian source when the catalog has no entry, so an Indonesian sentence coming back is
 * proof that the catalog is missing.
 */
import { describe, expect, it } from "vitest";

import { en } from "./en";
import {
  REQUIREMENT_KINDS,
  REQUIREMENT_SOURCES,
  SKILL_FINDING_CODES,
  SKILL_FINDINGS,
  requirementRecovery,
  skillFindingText,
} from "../labels";

const INDONESIAN_STEP = /\b(Setujui|Jalankan|Pulihkan|Impor|Hapus|Karantina|Penuhi)\b/;

describe("skill recovery speaks the owner's language", () => {
  it("has an English sentence for every requirement kind", () => {
    for (const kind of REQUIREMENT_KINDS) {
      expect(requirementRecovery(kind, "media.render.3d")).not.toMatch(INDONESIAN_STEP);
    }
  });

  it("keeps the requirement name in the sentence so the step stays specific", () => {
    expect(requirementRecovery("asset", "forest-giant")).toContain("forest-giant");
    expect(requirementRecovery("template", "earth_globe@1")).toContain("earth_globe@1");
  });

  it("translates every finding code the API can report", () => {
    for (const code of SKILL_FINDING_CODES) {
      const message = skillFindingText(code, "unused");
      expect(message).not.toBe("unused");
      expect(message).not.toMatch(INDONESIAN_STEP);
    }
  });

  it("keeps an unknown code's own message rather than inventing words", () => {
    expect(skillFindingText("skill.future_code", "Something new happened")).toBe(
      "Something new happened",
    );
  });

  it("has a catalog entry for every sentence the dashboard can produce", () => {
    const missing = [...REQUIREMENT_SOURCES, ...Object.values(SKILL_FINDINGS)].filter(
      (source) => !(source in en),
    );
    expect(missing).toEqual([]);
  });
});
