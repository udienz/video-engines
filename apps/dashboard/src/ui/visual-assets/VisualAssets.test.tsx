import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../api/client";
import { setLocale } from "../preferences";
import { VisualAssets } from "./VisualAssets";

const NOW = "2026-12-17T10:00:00Z";
const JOB = "33333333-3333-3333-3333-333333333333";
const DEMAND = "44444444-4444-4444-4444-444444444444";

const status: Schemas["WorkStatus"] = {
  gate: { ok: false, code: "resource.production_busy", detail: { production_busy: true }, checked_at: NOW },
  limits: { preview_seconds: 5, preview_concurrency: 1, max_batch_items: 50 },
  counts: { assets: 7, draft: 2, approved: 3, quarantined: 1, previews: 4, batch_items_failed: 0 },
  queue: { waiting: 2, running: 0, failed: 1, jobs: 12 },
  schedules: 1,
  enabled: true,
};

const job: Schemas["JobView"] = {
  id: JOB,
  kind: "preview",
  status: "queued",
  version_id: null,
  batch_id: null,
  batch_item_id: null,
  fingerprint: null,
  reason: "resource.production_busy",
  attempts: 0,
  generation: 1,
  result: {},
  params: {},
  next_attempt_at: NOW,
  lease_expires_at: null,
  created_at: NOW,
  started_at: null,
  finished_at: null,
  allowed_actions: ["pause", "cancel"],
};

let replies: Record<string, unknown> = {};
let sent: { method: string; path: string }[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  sent = [];
  // These assertions read the Indonesian copy; English has its own App-level coverage.
  setLocale("id");
  replies = {
    "GET /api/v1/owner/visual-assets/work/status": status,
    "GET /api/v1/owner/visual-assets": { items: [], next_cursor: null },
    "GET /api/v1/owner/visual-assets/work/jobs": { items: [job], next_before: null },
    "GET /api/v1/owner/visual-assets/work/imports": { items: [] },
    [`POST /api/v1/owner/visual-assets/work/jobs/${JOB}/pause`]: { ...job, status: "paused" },
  };
  vi.stubGlobal("fetch", async (request: Request | string, init?: RequestInit) => {
    const url = typeof request === "string" ? new URL(request, "https://ui.test") : new URL(request.url);
    const method = typeof request === "string" ? (init?.method ?? "GET") : request.method;
    const path = url.pathname;
    sent.push({ method, path });
    const key = `${method} ${path}${url.search}`;
    const reply = replies[key] ?? replies[`${method} ${path}`];
    if (reply === undefined) {
      return json({ error: { code: "auth.unauthorized", message: "Sign in" } }, 401);
    }
    return reply instanceof Response ? reply.clone() : json(reply);
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("Visual Asset Studio", () => {
  it("counts what the API reports and names the gate that holds work back", async () => {
    render(<VisualAssets route={["visual-assets"]} />);

    expect(await screen.findByText("Menunggu tinjauan")).toBeTruthy();
    expect(screen.getByText("Produksi sedang berjalan; pekerjaan ditunda")).toBeTruthy();
    const assets = screen.getByText("Aset").closest("li");
    expect(assets?.textContent).toBe("Aset7");
  });

  it("pauses a queued job through the work route the API exposes", async () => {
    render(<VisualAssets route={["visual-assets", "queue"]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Jeda" }));

    await vi.waitFor(() =>
      expect(sent.some((call) => call.method === "POST" && call.path.endsWith(`/jobs/${JOB}/pause`))).toBe(
        true,
      ),
    );
  });

  it("uploads bytes under the API prefix the ingress keeps for it", async () => {
    const { uploadObject } = await import("./api");
    replies["PUT /api/v1/owner/visual-assets/objects/abc?content_type=image%2Fpng"] = {
      artifact_id: "a-1",
      sha256: "abc",
      bytes: 3,
      created: true,
    };
    const uploaded = await uploadObject(new Blob([new Uint8Array([1, 2, 3])]), "abc", "image/png");

    expect(uploaded.artifact_id).toBe("a-1");
    expect(sent.filter((call) => call.method === "PUT")).toEqual([
      { method: "PUT", path: "/api/v1/owner/visual-assets/objects/abc" },
    ]);
  });

  it("opens the Asset Demands inbox and links each demand to its page", async () => {
    replies["GET /api/v1/owner/visual-assets/demands"] = {
      items: [
        {
          id: DEMAND,
          concept: "Timun Mas berlari",
          category: "character",
          state: "open",
          projection: "any",
          style: null,
          priority: 50,
          actions: ["run"],
          features: ["green dress"],
          factuality: "any",
          preferred_formats: [],
          videos: 1,
          required_videos: 1,
          candidates: 0,
          waiting_reason: "no_compatible_asset",
          created_at: NOW,
          updated_at: NOW,
          closed_at: null,
        },
      ],
      total: 1,
      next_before: null,
    };

    render(<VisualAssets route={["visual-assets", "demands"]} />);

    const link = await screen.findByRole("link", { name: "Timun Mas berlari" });
    expect(link.getAttribute("href")).toBe(`#/visual-assets/demands/${DEMAND}`);
    expect(screen.getByText("no_compatible_asset")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Permintaan Aset" }).getAttribute("href")).toBe(
      "#/visual-assets/demands",
    );
  });
});
