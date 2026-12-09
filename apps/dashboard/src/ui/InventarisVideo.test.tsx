import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../api/client";
import { App } from "./App";

const STAGES = { render: "done", qc: "passed", approval: "approved", publication: "published" };

const item: Schemas["ItemRow"] = {
  package_id: "fractal-pola-alam_id_short_std",
  package_revision: "1.0",
  artifact_type: "handoff",
  topic_id: "TOP-FRACTAL-001",
  posisi: "di_engine",
  title: "Pola alam",
  editorial_status: "approved_for_handoff",
  editorial_synced_at: null,
  repository: null,
  repository_synced_at: null,
  first_seen_by: "video_editorial",
  created_at: "2026-12-08T10:00:00Z",
  updated_at: "2026-12-09T08:00:00Z",
  engine: { status: "done", stage: null, reason_code: null, stages: STAGES },
  workflow_instance_id: null,
  published_at: null,
  published_url: null,
};

function video(over: Partial<Schemas["VideoRow"]>): Schemas["VideoRow"] {
  return {
    video_id: "fractal-pola-alam_id_short_std",
    family_id: "fam_X",
    topic_id: "TOP-FRACTAL-001",
    topic_title: "Fractal",
    series_id: "SER-FRACTAL-001",
    series_title: "Pola alam",
    episode_number: 3,
    family_title: null,
    lang: "id",
    language: "id-ID",
    format: "short",
    edition: "std",
    finalized_at: null,
    package_count: 1,
    title: "Pola alam",
    latest: item,
    ...over,
  };
}

const english = video({ video_id: "fractal-pola-alam_en_short_std", lang: "en", language: "en-US", latest: null, title: null, package_count: 0 });
const indonesian = video({ finalized_at: "2026-12-09T09:00:00Z" });

const event: Schemas["VideoTimelineEvent"] = {
  id: "qc.completed:1",
  kind: "qc.completed",
  source: "engine",
  occurred_at: "2026-12-08T11:00:00Z",
  recorded_at: "2026-12-08T11:00:00Z",
  late: false,
  approximate: false,
  detail: { verdict: "PASS" },
  job_id: null,
  artifact_id: null,
  url: null,
  package_id: "fractal-pola-alam_id_short_std",
  package_revision: "1.0",
};

let replies: Record<string, unknown> = {};
let urls: string[] = [];

beforeEach(() => {
  urls = [];
  replies = {
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t" },
    "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
    "GET /api/v1/owner/videos": { items: [english, indonesian], total: 2, page: 1, page_size: 100 },
    "GET /api/v1/owner/videos/fractal-pola-alam_id_short_std": {
      video: indonesian,
      revisions: [{ video_revision: 1, item }],
      timeline: [event],
    },
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    urls.push(request.url);
    const reply = replies[`${request.method} ${new URL(request.url).pathname}`];
    if (reply === undefined) {
      return new Response(JSON.stringify({ error: { code: "x", message: "no" } }), { status: 404 });
    }
    return new Response(JSON.stringify(reply), { headers: { "content-type": "application/json" } });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("Inventaris per Video", () => {
  it("groups Videos under Topic, Series, and Episode, one row per Video", async () => {
    window.location.hash = "#/inventaris/video";
    render(<App />);

    const topic = await screen.findByRole("region", { name: "Topic Fractal" });
    expect(within(topic).getByRole("heading", { name: "Pola alam", level: 4 })).toBeTruthy();
    expect(within(topic).getByRole("heading", { name: "Episode 3", level: 5 })).toBeTruthy();
    const links = within(topic).getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual([
      "#/inventaris/video/fractal-pola-alam_en_short_std",
      "#/inventaris/video/fractal-pola-alam_id_short_std",
    ]);
    expect(within(topic).getByText("Final")).toBeTruthy();
    expect(within(topic).getByText("Belum final")).toBeTruthy();
  });

  it("sends the filters to the API and keeps them in the address", async () => {
    window.location.hash = "#/inventaris/video";
    render(<App />);

    fireEvent.change(await screen.findByLabelText("Bahasa"), { target: { value: "id" } });
    fireEvent.change(screen.getByLabelText("Final"), { target: { value: "true" } });
    expect(window.location.hash).toContain("lang=id");
    expect(window.location.hash).toContain("final=true");
    await waitFor(() => expect(urls.some((u) => u.includes("lang=id") && u.includes("final=true"))).toBe(true));
  });

  it("opens a Video with its revisions and filters the timeline by tab", async () => {
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    render(<App />);

    expect(await screen.findByRole("heading", { name: "fractal-pola-alam_id_short_std" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "fractal-pola-alam_id_short_std / 1.0" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "QC" }));
    expect(await screen.findByText("Terjadi", { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Approval" }));
    expect(await screen.findByText("Belum ada keputusan approval.")).toBeTruthy();
  });
});
