import { beforeEach, describe, expect, it } from "vitest";
import { setLocale } from "../preferences";
import { blocks, verdict } from "./qcSeverity";

describe("QC finding severity", () => {
  beforeEach(() => setLocale("id"));
  it("never blocks a finding that passed", () => {
    for (const severity of ["info", "warning", "failure", "critical", undefined]) {
      expect(blocks({ passed: true, severity })).toBe(false);
      expect(verdict({ passed: true, severity })).toBe("Lolos");
    }
  });

  it("blocks failures and critical findings", () => {
    for (const severity of ["failure", "critical"]) {
      expect(blocks({ passed: false, severity })).toBe(true);
      expect(verdict({ passed: false, severity })).toBe("Gagal");
    }
  });

  it("reports info and warning without blocking", () => {
    for (const severity of ["info", "warning"]) {
      expect(blocks({ passed: false, severity })).toBe(false);
      expect(verdict({ passed: false, severity })).toBe("Peringatan");
    }
  });

  it("keeps a finding without a severity blocking, as it was before D30", () => {
    expect(blocks({ passed: false })).toBe(true);
    expect(verdict({ passed: false })).toBe("Gagal");
  });
});
