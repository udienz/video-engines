/**
 * Labels kept in tables and passed to `translate()` through a variable escape the call-site scan
 * of `scripts/check-i18n.mjs`, because the argument is not a literal. This test closes that gap
 * for the tables that render account roles, statuses and the settings tabs: on the English
 * dashboard they must read in English, not fall back to the Indonesian source string.
 */
import { describe, expect, it } from "vitest";

import { en } from "./en";
import { ROLES, STATUSES } from "../views/Users";
import { TABS } from "../views/Settings";
import { SCIENCE_LABEL } from "../visual-assets/api";
import { VISION_ERRORS, VISION_SOURCES, VISION_STATUS } from "../views/VisionConnection";

function missing(labels: readonly string[]): string[] {
  return labels.filter((label) => !(label in en));
}

describe("label tables reach the English catalog", () => {
  it("translates every role and status label", () => {
    expect(missing([...ROLES.map(([, label]) => label), ...STATUSES.map(([, label]) => label)])).toEqual([]);
  });

  it("translates every settings tab label", () => {
    expect(missing(TABS.map(([, label]) => label))).toEqual([]);
  });

  it("translates the subjects, kinds and accuracy of the scientific library", () => {
    expect(missing(Object.values(SCIENCE_LABEL))).toEqual([]);
  });

  it("translates every vision route error, source, and status", () => {
    expect(
      missing([
        ...Object.values(VISION_ERRORS),
        ...Object.values(VISION_SOURCES),
        ...Object.values(VISION_STATUS).map(([label]) => label),
      ]),
    ).toEqual([]);
  });
});
