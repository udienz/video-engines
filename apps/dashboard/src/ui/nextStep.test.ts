import holdReasons from "../../../../services/api/src/ve_api/studio/hold_reasons.json";
import { beforeEach, describe, expect, it } from "vitest";
import { nextStep, type EngineState, type VideoState } from "./nextStep";
import { setLocale } from "./preferences";

const studio = (over: Partial<VideoState> = {}): VideoState => ({
  studio: true,
  editorialStatus: "in_review",
  shadow: false,
  pendingGate: null,
  tasks: [],
  engine: null,
  ...over,
});

const sent = (engine: EngineState | null) => studio({ editorialStatus: "approved_for_handoff", engine });
const stages = (publication: string) => ({ render: "done", qc: "passed", approval: "approved", publication });

describe("nextStep", () => {
  // The sentences below are the Indonesian copy; English has its own coverage in App.test.
  beforeEach(() => setLocale("id"));

  it("offers corrections only for owner rejections", () => {
    expect(nextStep(studio({ editorialStatus: "rejected", ownerRejected: true })).actions).toEqual(["request_changes"]);
    for (const status of ["rejected", "superseded"]) {
      expect(nextStep(studio({ editorialStatus: status }))).toMatchObject({ waiting: "none", actions: [] });
    }
  });

  it("a shadow Video in review offers promotion instead of approval", () => {
    const step = nextStep(studio({ shadow: true, pendingGate: "script_review" }));
    expect(step).toMatchObject({ waiting: "owner", actions: ["promote"] });
    expect(step.now).toMatch(/shadow/);
  });

  it("a script waiting for the owner offers the three decisions", () => {
    expect(nextStep(studio({ pendingGate: "script_review" }))).toMatchObject({
      waiting: "owner",
      actions: ["approve_script", "request_changes", "reject_script"],
    });
  });

  it("asks for nothing while the pictures of an approved script are being made", () => {
    const step = nextStep(studio({ scriptApproved: true, scriptAuto: true, makingVisuals: true }));
    expect(step).toMatchObject({ waiting: "system", actions: ["open_visuals"] });
  });

  it("a package waiting to be sent offers the send decision", () => {
    expect(nextStep(studio({ editorialStatus: "approved", pendingGate: "pre_handoff" }))).toMatchObject({
      waiting: "owner",
      actions: ["approve_handoff", "reject_handoff"],
    });
  });

  it("a held task comes first and says why", () => {
    const step = nextStep(
      studio({
        pendingGate: "script_review",
        tasks: [{
          kind: "revise", status: "hold", hold_reason: "runner.timeout",
          hold_help: { code: "opencode.timeout", ...holdReasons["opencode.timeout"] },
        }],
      }),
    );
    expect(step.now).toContain(holdReasons["opencode.timeout"].action);
    expect(step.link).toEqual({ href: "#/pengaturan/ai", label: "Buka Pengaturan AI" });
    expect(step).toMatchObject({ waiting: "owner", actions: ["retry_task", "open_tasks"] });
    expect(step.now).toContain("runner.timeout");
    expect(nextStep(studio({ tasks: [{ kind: "revise", status: "hold" }] })).now).toContain("Penyebab tidak tercatat");
    expect(nextStep(studio({
      editorialStatus: "revision_required",
      tasks: [{ kind: "revise", status: "cancelled" }],
    })).actions).toEqual(["request_changes", "open_tasks"]);
    expect(nextStep(studio({ editorialStatus: "on_hold", missingFields: "taxonomy.themes" })).now).toContain("taxonomy.themes");
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "destination.unresolved" })).actions).toEqual(["open_corrections", "repackage"]);
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.brand_mismatch" })).now).toContain("Pilih format");
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.visuals_pending" })).actions).toEqual(["open_visuals", "repackage"]);
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.animation_workflow_unavailable" })).now).toContain("belum terpasang");
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.narration_mismatch" })).now).toContain("Naskah narasi");
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.animation_2d_disabled" })).actions).toEqual(["open_corrections", "repackage"]);
    expect(nextStep(studio({ editorialStatus: "on_hold", gateFailure: "intake.rejected", targetPlatformConflict: true })).actions).toEqual(["open_corrections", "open_publication_settings", "repackage"]);
    const animationHeld = nextStep(studio({ editorialStatus: "on_hold", gateFailure: "studio.animation_template_unavailable" }));
    expect(animationHeld.now).toContain("Tunggu worker yang mendukung template");
    expect(animationHeld.actions).toEqual(["repackage"]);
    expect(nextStep(studio({
      editorialStatus: "revision_required",
      tasks: [{ kind: "revise", status: "failed" }],
    })).actions).toEqual(["request_changes", "open_tasks"]);
  });

  it("an open task waits for the runner, queued or running", () => {
    const queued = nextStep(studio({ editorialStatus: "draft", tasks: [{ kind: "develop", status: "queued" }] }));
    expect(queued).toMatchObject({ waiting: "runner", actions: ["open_tasks"] });
    expect(queued.now).toMatch(/antre/);
    const running = nextStep(
      studio({ editorialStatus: "approved", tasks: [{ kind: "package", status: "claimed" }] }),
    );
    expect(running.now).toMatch(/sedang dikerjakan/);
  });

  it("states without an open task tell the owner what to do", () => {
    expect(nextStep(studio({ editorialStatus: "draft" })).waiting).toBe("owner");
    expect(nextStep(studio({ editorialStatus: "revision_required" })).actions).toEqual(["open_tasks", "open_audit"]);
    expect(nextStep(studio({ editorialStatus: "in_review", scriptApproved: true }))).toMatchObject({
      waiting: "owner",
      actions: ["repackage", "open_tasks"],
    });
    expect(nextStep(studio({ editorialStatus: "approved" })).actions).toEqual(["repackage"]);
    expect(nextStep(studio({ editorialStatus: "on_hold" })).actions).toEqual(["repackage"]);
    const documents = nextStep(
      studio({ editorialStatus: "on_hold", gateFailure: "gate.pre_handoff_failed", documentGaps: ["videos/x/handoff.md"] }),
    );
    expect(documents.actions).toEqual(["open_documents", "repackage"]);
    expect(documents.now).toContain("videos/x/handoff.md");
  });

  it("a Video that waits for a visual says what is missing and opens the Visual tab", () => {
    const wait = [{ concept: "Timun Mas berlari", reason: "no_compatible_asset", demandId: "d-1" }];
    const approved = nextStep(studio({ editorialStatus: "approved", visualWait: wait }));
    expect(approved).toMatchObject({ waiting: "system", actions: ["open_visuals", "open_tasks"] });
    expect(approved.now).toContain("Timun Mas berlari");
    expect(approved.now).toContain("Menunggu pencarian di katalog gratis");
    const stuck = [{ ...wait[0], reason: "candidate_waits_for_review" }];
    expect(nextStep(studio({ editorialStatus: "approved", visualWait: stuck })).waiting).toBe("owner");
    expect(nextStep(studio({ editorialStatus: "in_review", visualWait: wait })).actions).toEqual([
      "open_visuals",
      "open_tasks",
    ]);
    const review = nextStep(
      studio({ pendingGate: "script_review", visualWait: wait }),
    );
    expect(review.actions).toEqual(["open_visuals", "approve_script", "request_changes", "reject_script"]);
    expect(review.now).toContain("Timun Mas berlari");
  });

  it("a sent Video follows the engine through render, QC, approval, and upload", () => {
    expect(nextStep(sent(null)).actions).toEqual(["refresh", "open_audit"]);
    expect(nextStep(sent({ status: "accepted" }))).toMatchObject({ waiting: "system", actions: ["open_job"] });
    expect(nextStep(sent({ status: "in_progress", stage: "rendering" })).now).toMatch(/dibuat/);
    expect(nextStep(sent({ status: "in_progress", stage: "checking" })).now).toMatch(/QC/);
    expect(nextStep(sent({ status: "hold" }))).toMatchObject({ waiting: "owner", actions: ["open_job"] });
    expect(nextStep(sent({ status: "failed" })).waiting).toBe("owner");
    expect(nextStep(sent({ status: "cancelled" })).waiting).toBe("none");
    expect(nextStep(sent({ status: "awaiting_approval" }))).toMatchObject({
      waiting: "owner",
      actions: ["open_publish"],
    });
    expect(nextStep(sent({ status: "done", stages: stages("none") })).waiting).toBe("owner");
    expect(nextStep(sent({ status: "done", stages: stages("uploading") })).waiting).toBe("system");
    expect(nextStep(sent({ status: "done", stages: stages("published") })).waiting).toBe("none");
    expect(nextStep(sent({ status: "done", stages: stages("failed") })).waiting).toBe("owner");
  });

  it("a Git Video is an archive until its package reaches the engine", () => {
    const git = (over: Partial<VideoState>) => nextStep(studio({ studio: false, ...over }));
    expect(git({ editorialStatus: "draft" })).toMatchObject({ waiting: "none", actions: [] });
    expect(git({ editorialStatus: "approved_for_handoff", engine: { status: "awaiting_approval" } }).actions).toEqual([
      "open_publish",
    ]);
    // A Git Video's script is never approved in Studio, even with a gate row.
    expect(git({ pendingGate: "script_review" }).actions).toEqual([]);
  });

  it("a Studio Video that passed QC always waits for the owner", () => {
    const passed = { status: "awaiting_approval", stages: { render: "done", qc: "passed" } };
    for (const over of [
      { stopAt: "ready" as const },
      { stopAt: "publish" as const, autoPrivate: false },
      { stopAt: "publish" as const, autoPrivate: true }, // a Video made before 2026-12-16
    ]) {
      const step = nextStep(studio({ editorialStatus: "approved_for_handoff", engine: passed, ...over }));
      expect(step).toMatchObject({ waiting: "owner", actions: ["open_publish"] });
      expect(step.now).toMatch(/^Siap terbit: /);
    }
  });

  it("a script that passed by itself can be sent back until the Video is published", () => {
    const after = (over: Partial<VideoState>) => nextStep(studio({ scriptAuto: true, ...over })).actions;
    expect(after({ editorialStatus: "approved", tasks: [{ kind: "package", status: "queued" }] })).toContain(
      "request_changes",
    );
    expect(after({ editorialStatus: "approved_for_handoff", engine: sent(null).engine })).toContain("request_changes");
    expect(
      after({ editorialStatus: "approved_for_handoff", engine: { status: "done", stages: stages("published") } }),
    ).not.toContain("request_changes");
    expect(nextStep(studio({ editorialStatus: "approved", scriptAuto: false })).actions).not.toContain(
      "request_changes",
    );
  });
});
