import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../api/client";
import { App } from "./App";

const JOB = "22222222-2222-2222-2222-222222222222";
const ARTIFACT = "33333333-3333-3333-3333-333333333333";
const STAGES = { render: "done", qc: "passed", approval: "approved", publication: "published" };

const published: Schemas["ItemRow"] = {
  package_id: "PH-FRACTAL-001",
  package_revision: "1.10",
  title: "Fractal",
  editorial_status: "ready",
  editorial_synced_at: "2026-12-09T08:00:00Z",
  repository: { url: "https://github.com/udienz/video-editorial", path: "topics/fractal", commit: "abc1234" },
  repository_synced_at: "2026-12-09T07:00:00Z",
  first_seen_by: "video_editorial",
  created_at: "2026-12-08T10:00:00Z",
  engine: { status: "done", stage: null, reason_code: null, stages: STAGES },
  workflow_instance_id: JOB,
  published_at: "2026-12-08T12:00:00Z",
  published_url: "https://www.youtube.com/watch?v=abc",
};
const unreported: Schemas["ItemRow"] = {
  ...published,
  package_id: "PH-OLD-002",
  package_revision: "1",
  title: null,
  editorial_status: null,
  editorial_synced_at: null,
  repository: null,
  repository_synced_at: null,
  first_seen_by: "engine",
  engine: { status: "failed", stage: null, reason_code: "approval.rejected", stages: STAGES },
  published_at: null,
  published_url: null,
};

function event(over: Partial<Schemas["TimelineEvent"]>): Schemas["TimelineEvent"] {
  return {
    id: "x",
    kind: "intake.accepted",
    source: "engine",
    occurred_at: "2026-12-08T10:00:00Z",
    recorded_at: "2026-12-08T10:00:00Z",
    late: false,
    approximate: false,
    detail: {},
    job_id: JOB,
    artifact_id: null,
    url: null,
    ...over,
  };
}

const timeline: Schemas["TimelineEvent"][] = [
  event({
    id: "ext:video_editorial:e1",
    kind: "editorial.status_changed",
    source: "video_editorial",
    occurred_at: "2026-12-08T09:00:00Z",
    recorded_at: "2026-12-09T08:00:00Z",
    late: true,
    job_id: null,
    detail: { from_status: null, to_status: "ready" },
  }),
  event({ id: "intake.accepted:1" }),
  event({
    id: "render.attempt_finished:1",
    kind: "render.attempt_finished",
    occurred_at: "2026-12-08T11:00:00Z",
    recorded_at: "2026-12-08T11:00:00Z",
    artifact_id: ARTIFACT,
    detail: { attempt_number: 1, state: "SUCCEEDED" },
  }),
  event({
    id: "publication.published:1",
    kind: "publication.published",
    occurred_at: "2026-12-08T12:00:00Z",
    recorded_at: "2026-12-08T12:00:00Z",
    approximate: true,
    url: "https://www.youtube.com/watch?v=abc",
  }),
];

let replies: Record<string, unknown> = {};
let urls: string[] = [];

beforeEach(() => {
  urls = [];
  replies = {
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t" },
    "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
    "GET /api/v1/owner/inventory": { items: [published, unreported], next: null },
    "GET /api/v1/owner/inventory/PH-FRACTAL-001/1.10": {
      item: published,
      timeline,
      editorial_authority: "video_editorial",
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

describe("Inventaris", () => {
  it("renders the list with editorial and engine status in separate columns", async () => {
    window.location.hash = "#/inventaris";
    render(<App />);

    const table = await screen.findByRole("table", { name: "Daftar inventaris" });
    const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual(["ID", "Revisi", "Status editorial", "Status engine", "Tanggal terbit", "Sumber"]);
    const row = within(table).getByRole("link", { name: "PH-FRACTAL-001" }).closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell").map((c) => c.textContent);
    expect(cells[1]).toBe("1.10");
    expect(cells[2]).toContain("Siap");
    expect(cells[3]).toContain("Selesai");
    expect(within(row).getByRole("link", { name: "PH-FRACTAL-001" }).getAttribute("href")).toBe(
      "#/inventaris/PH-FRACTAL-001/1.10",
    );
  });

  it('shows "Belum dilaporkan Video Editorial" for a null editorial status', async () => {
    window.location.hash = "#/inventaris";
    render(<App />);

    const table = await screen.findByRole("table", { name: "Daftar inventaris" });
    const row = within(table).getByRole("link", { name: "PH-OLD-002" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Belum dilaporkan Video Editorial")).toBeTruthy();
    expect(within(row).getByText("Gagal")).toBeTruthy();
    expect(within(row).getByText("Engine")).toBeTruthy();
  });

  it("keeps filters in the address and sends them to the API", async () => {
    window.location.hash = "#/inventaris";
    render(<App />);

    const select = await screen.findByLabelText("Status editorial");
    fireEvent.change(select, { target: { value: "ready" } });

    expect(window.location.hash).toBe("#/inventaris?editorial_status=ready");
    await waitFor(() => expect(urls.some((u) => u.includes("editorial_status=ready"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Status engine"), { target: { value: "failed" } });
    expect(window.location.hash).toContain("engine_status=failed");
  });

  it("restores filters from the address", async () => {
    window.location.hash = "#/inventaris?editorial_status=ready&q=fractal";
    render(<App />);

    expect(((await screen.findByLabelText("Status editorial")) as HTMLSelectElement).value).toBe("ready");
    expect((screen.getByLabelText("Cari ID atau judul") as HTMLInputElement).value).toBe("fractal");
  });

  it("marks a late event and an approximate publication", async () => {
    window.location.hash = "#/inventaris/PH-FRACTAL-001/1.10";
    render(<App />);

    const list = await screen.findByRole("list", { name: "Riwayat" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(4);
    expect(within(items[0]).getByText("dicatat susulan")).toBeTruthy();
    expect(within(items[0]).getByText("Video Editorial")).toBeTruthy();
    expect(within(items[3]).getByText("perkiraan")).toBeTruthy();
    expect(within(items[1]).queryByText("dicatat susulan")).toBeNull();
  });

  it("shows authority, both statuses, and the sync time of each producer", async () => {
    window.location.hash = "#/inventaris/PH-FRACTAL-001/1.10";
    render(<App />);

    expect(await screen.findByText("Otoritas status editorial: Video Editorial")).toBeTruthy();
    expect(screen.getByText("Sinkronisasi Video Editorial")).toBeTruthy();
    expect(screen.getByText("Sinkronisasi Git Repository")).toBeTruthy();
    expect(screen.getByText("topics/fractal")).toBeTruthy();
  });

  it("links timeline events to the job and the YouTube URL", async () => {
    window.location.hash = "#/inventaris/PH-FRACTAL-001/1.10";
    render(<App />);

    const list = await screen.findByRole("list", { name: "Riwayat" });
    const hrefs = within(list).getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(hrefs).toContain(`#/jobs/${JOB}`);
    expect(hrefs).toContain(`#/audit/artifact/${ARTIFACT}`);
    const video = within(list).getByRole("link", { name: "Buka video terbit" });
    expect(video.getAttribute("href")).toBe("https://www.youtube.com/watch?v=abc");
    expect(video.getAttribute("rel")).toContain("noopener");
  });

  it("does not link a URL that is not https", async () => {
    window.location.hash = "#/inventaris/PH-FRACTAL-001/1.10";
    replies["GET /api/v1/owner/inventory/PH-FRACTAL-001/1.10"] = {
      item: { ...published, published_url: "javascript:alert(1)" },
      timeline: [event({ url: "javascript:alert(1)", kind: "publication.published" })],
      editorial_authority: "video_editorial",
    };
    render(<App />);

    await screen.findByRole("list", { name: "Riwayat" });
    expect(screen.queryByRole("link", { name: "Buka video terbit" })).toBeNull();
  });

  it("has no action buttons", async () => {
    window.location.hash = "#/inventaris/PH-FRACTAL-001/1.10";
    const { unmount } = render(<App />);
    await screen.findByRole("list", { name: "Riwayat" });
    const forbidden = /retry|ulang|approve|setujui|edit|ubah|kirim|batalkan|hapus/i;
    const main = screen.getByRole("main");
    expect(within(main).queryAllByRole("button", { name: forbidden })).toEqual([]);
    unmount();

    window.location.hash = "#/inventaris";
    render(<App />);
    await screen.findByRole("table", { name: "Daftar inventaris" });
    expect(within(screen.getByRole("main")).queryAllByRole("button", { name: forbidden })).toEqual([]);
  });

  it("says why the list is empty and what fills it", async () => {
    window.location.hash = "#/inventaris";
    replies["GET /api/v1/owner/inventory"] = { items: [], next: null };
    render(<App />);

    expect(await screen.findByText(/Belum ada paket/)).toBeTruthy();
  });

  it("says when an item does not exist", async () => {
    window.location.hash = "#/inventaris/PH-NONE/1";
    render(<App />);

    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
