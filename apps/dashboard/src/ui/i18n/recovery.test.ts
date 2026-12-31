import { afterEach, describe, expect, it } from "vitest";
import holdReasons from "../../../../../services/api/src/ve_api/studio/hold_reasons.json";
import { en } from "./en";
import { REQUIREMENT_SOURCES, SKILL_FINDINGS, requirementRecovery, skillFindingText } from "../labels";
import { readLocale, setLocale } from "../preferences";

const initial = readLocale();
afterEach(() => setLocale(initial));

describe("skill recovery", () => {
  it("covers the dynamic label tables in the English catalog", () => {
    for (const source of [...REQUIREMENT_SOURCES, ...Object.values(SKILL_FINDINGS),
      ...Object.values(holdReasons).flatMap((r) => [r.meaning, r.action, r.link_label ?? r.meaning])]) {
      expect(en[source]).toBeTruthy();
    }
  });

  it.each(["id", "en"])("names the exact dependency and automatic recovery in %s", (locale) => {
    setLocale(locale);
    const step = requirementRecovery("runtime", "npm:three@0.187.0");
    expect(step).toContain("npm:three@0.187.0");
    expect(step).toContain(locale === "id" ? "Pulihkan" : "Restore");
    expect(skillFindingText("skill.capability_missing", "unused")).toContain(
      locale === "id" ? "otomatis" : "automatically",
    );
    expect(skillFindingText("skill.future_code", "New detail")).toBe("New detail");
  });
});
