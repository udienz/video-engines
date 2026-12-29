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
    final_publication_id: null,
    package_count: 1,
    title: "Pola alam",
    latest: item,
    ...over,
  };
}

const english = video({ video_id: "fractal-pola-alam_en_short_std", lang: "en", language: "en-US", latest: null, title: null, package_count: 0 });
const PUBLICATION = "11111111-1111-1111-1111-111111111111";
const NOW = "2026-12-09T10:00:00Z";
const indonesian = video({ finalized_at: "2026-12-09T09:00:00Z", final_publication_id: PUBLICATION });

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

const current = {
  title: "Judul lama",
  description: "Deskripsi lama",
  tags: ["fraktal"],
  category_id: "27",
  license: "standard",
  embeddable: true,
  public_stats_viewable: true,
  contains_synthetic_media: true,
};
const metadataPath = `/api/v1/owner/publications/${PUBLICATION}/metadata`;

let replies: Record<string, unknown> = {};
let urls: string[] = [];
let posted: unknown[] = [];

beforeEach(() => {
  urls = [];
  posted = [];
  replies = {
    "GET /api/v1/owner/environment": { environment: "dev", production: false, session_seconds: 28800 },
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t" },
    "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
    "GET /api/v1/owner/preferences": {
      locale: "id",
      default: "en",
      options: ["en", "id"],
      updated_at: null,
    },
    "GET /api/v1/owner/videos": { items: [english, indonesian], total: 2, page: 1, page_size: 100 },
    [`GET ${metadataPath}`]: {
      publication_id: PUBLICATION,
      remote_url: "https://www.youtube.com/watch?v=abc",
      current,
      current_error: null,
      history: [],
    },
    "GET /api/v1/owner/videos/fractal-pola-alam_id_short_std": {
      video: indonesian,
      revisions: [
        { video_revision: 1, item, render_fingerprint: "abcdef0123456789", same_render_input_as: "1.0" },
      ],
      timeline: [event],
    },
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    urls.push(request.url);
    if (request.method === "POST") posted.push(JSON.parse(await request.clone().text()));
    const reply = replies[`${request.method} ${new URL(request.url).pathname}`];
    if (reply instanceof Response) return reply;
    if (reply === undefined) {
      return new Response(JSON.stringify({ error: { code: new URL(request.url).pathname.includes("/studio/videos/") ? "studio.video_not_found" : "x", message: "no" } }), { status: 404 });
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
  it("sorts the whole list on the server and shows it flat", async () => {
    replies["GET /api/v1/owner/views"] = { views: {}, page_sizes: [25, 50, 100] };
    replies["PUT /api/v1/owner/views/inventory_videos"] = { order: "asc" };
    window.location.hash = "#/inventaris/video";
    render(<App />);
    await screen.findByRole("region", { name: "Topic Fractal" });

    fireEvent.change(screen.getByLabelText("Urutkan"), { target: { value: "title:asc" } });

    await waitFor(() => expect(urls.some((url) => url.includes("sort=title&order=asc"))).toBe(true));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Topic Fractal" })).toBeNull());
    expect(await screen.findByRole("link", { name: indonesian.video_id })).toBeTruthy();
  });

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
    // One page holds both, so there is nothing to page through.
    expect(screen.queryByRole("navigation", { name: "Halaman" })).toBeNull();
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
    expect(screen.getByText("abcdef01")).toBeTruthy();
    expect(screen.getByText("sama dengan r1.0")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "QC" }));
    expect(await screen.findByText("Terjadi", { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Approval" }));
    expect(await screen.findByText("Belum ada keputusan approval.")).toBeTruthy();
  });

  it("changes only what the owner edited, with one key for the same change", async () => {
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    replies[`POST ${metadataPath}`] = { id: "u1", state: "APPLIED", changes: {}, error_code: null };
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: "Publikasi" }));
    const description = (await screen.findByLabelText("Deskripsi")) as HTMLTextAreaElement;
    expect(description.value).toBe("Deskripsi lama");
    fireEvent.change(description, { target: { value: "Deskripsi baru" } });
    fireEvent.change(screen.getByLabelText("Alasan perubahan"), { target: { value: "perbaiki tautan" } });
    fireEvent.click(screen.getByRole("button", { name: "Ubah di YouTube" }));

    expect(await screen.findByText("Metadata di YouTube sudah diubah.")).toBeTruthy();
    expect(posted).toHaveLength(1);
    const sent = posted[0] as { idempotency_key: string; reason: string; changes: Record<string, unknown> };
    expect(sent.changes).toEqual({ description: "Deskripsi baru" });
    expect(sent.reason).toBe("perbaiki tautan");
    expect(sent.idempotency_key.length).toBeGreaterThanOrEqual(8);
  });

  it("sends nothing when nothing changed, and says why a refusal happened", async () => {
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: "Publikasi" }));
    await screen.findByLabelText("Judul");
    fireEvent.change(screen.getByLabelText("Alasan perubahan"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Ubah di YouTube" }));
    expect(await screen.findByText("Tidak ada yang berubah.")).toBeTruthy();
    expect(posted).toHaveLength(0);

    replies[`POST ${metadataPath}`] = {
      id: "u2",
      state: "FAILED",
      changes: { title: "Baru" },
      error_code: "publish.scope_insufficient",
    };
    fireEvent.change(screen.getByLabelText("Judul"), { target: { value: "Baru" } });
    fireEvent.click(screen.getByRole("button", { name: "Ubah di YouTube" }));
    expect(await screen.findByText(/sambungkan ulang tujuan di Pengaturan/)).toBeTruthy();
  });

  it("records a manual TikTok export as evidence without making a PUBLISHED result", async () => {
    const artifactId = "44444444-4444-4444-4444-444444444444";
    const exportId = "55555555-5555-5555-5555-555555555555";
    const document = {
      caption: "Caption TikTok dengan kredit dan footer",
      checklist: [
        "The caption, credits, and description footer are copied unchanged.",
        "Confirm the AI-generated label and any paid promotion labels in TikTok.",
        "Posting this manually is recorded as manual export evidence, not an API publication.",
      ],
      issues: [],
    };
    const exportRow = (state: string) => ({
      id: exportId,
      artifact_id: artifactId,
      destination_id: "tiktok-science",
      video_id: "fractal-pola-alam_id_short_std",
      sha256: "a".repeat(64),
      state,
      document,
      note: null,
      created_by: "owner",
      created_at: NOW,
      confirmed_by: state === "CONFIRMED" ? "owner" : null,
      confirmed_at: state === "CONFIRMED" ? NOW : null,
    });
    replies["GET /api/v1/owner/videos/fractal-pola-alam_id_short_std/other-platforms"] = {
      published_artifact_id: PUBLICATION,
      protection: "ready",
      review_artifact_id: artifactId,
      targets: [
        {
          platform: "tiktok",
          destination_id: "tiktok-science",
          label: "TikTok sains",
          readiness: "ready",
          state: "ready",
        },
      ],
      target_plans: {},
    };
    replies["GET /api/v1/owner/tiktok/manual-exports"] = [];
    replies["GET /api/v1/owner/tiktok/manual-export-preview"] = { document };
    replies["POST /api/v1/owner/tiktok/manual-exports"] = exportRow("AWAITING");
    replies["POST /api/v1/owner/tiktok/manual-exports/55555555-5555-5555-5555-555555555555/confirm"] =
      exportRow("CONFIRMED");
    const copied: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: (value: string) => { copied.push(value); return Promise.resolve(); } },
      configurable: true,
    });
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: "Publikasi" }));
    expect(await screen.findByRole("heading", { name: "Ekspor manual TikTok · TikTok sains" })).toBeTruthy();
    expect(screen.getByText(/tidak membuat status PUBLISHED/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Lihat pratinjau ekspor" }));
    expect(await screen.findByText(document.caption)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Confirm the AI-generated label and any paid promotion labels in TikTok." })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Salin caption" }));
    expect(copied).toEqual([document.caption]);

    replies["GET /api/v1/owner/tiktok/manual-exports"] = [exportRow("AWAITING")];
    fireEvent.click(screen.getByRole("button", { name: "Mulai ekspor manual" }));
    await waitFor(() => expect(urls.some((url) => url.endsWith("/tiktok/manual-exports"))).toBe(true));
    expect(await screen.findByText(/Menunggu konfirmasi/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Unduh MP4" }).getAttribute("href")).toBe(
      `/api/v1/owner/tiktok/manual-exports/${exportId}/download`,
    );
    expect(screen.getByRole("link", { name: "Unduh MP4" }).getAttribute("download")).not.toBeNull();

    replies["GET /api/v1/owner/tiktok/manual-exports"] = [exportRow("CONFIRMED")];
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi sudah diunggah" }));
    await waitFor(() => expect(urls.some((url) => url.includes(`/${exportId}/confirm`))).toBe(true));
    expect(await screen.findByText(/Sudah dikonfirmasi manual/)).toBeTruthy();
  });

  it("shows the history and why the platform could not be read", async () => {
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    replies[`GET ${metadataPath}`] = {
      publication_id: PUBLICATION,
      remote_url: null,
      current: null,
      current_error: "publish.scope_insufficient",
      history: [
        {
          id: "u0",
          publication_id: PUBLICATION,
          idempotency_key: "k",
          requested_by: "owner",
          requested_at: "2026-12-09T10:00:00Z",
          state: "APPLIED",
          changes: { title: "Satu", tags: ["a"] },
          before: null,
          after: {},
          error_code: null,
          finished_at: "2026-12-09T10:00:01Z",
          replayed: false,
        },
      ],
    };
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: "Publikasi" }));
    expect(await screen.findByText(/YouTube tidak bisa dibaca/)).toBeTruthy();
    expect(screen.getByText("Judul, Tag")).toBeTruthy();
    expect(screen.getByText("Berhasil")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ubah di YouTube" })).toBeNull();
  });
});

describe("Langkah berikutnya di Inventaris", () => {
  const draft = { ...item, package_id: "matahari-lenyap_id_short_std", editorial_status: "draft", engine: null };

  it("tells that a Git draft is a read-only archive", async () => {
    replies["GET /api/v1/owner/inventory/matahari-lenyap_id_short_std/1.0"] = { item: draft, timeline: [] };
    window.location.hash = "#/inventaris/matahari-lenyap_id_short_std/1.0";
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Langkah berikutnya" })).toBeTruthy();
    expect(screen.getByText(/Video arsip dari katalog Git lama/)).toBeTruthy();
    expect(posted).toEqual([]);
  });

  it("links a Studio Video to its Studio page with the step Studio computes", async () => {
    replies["GET /api/v1/owner/inventory/matahari-lenyap_id_short_std/1.0"] = { item: draft, timeline: [] };
    const path = "GET /api/v1/owner/studio/videos/matahari-lenyap_id_short_std";
    replies[path] = Response.json({ error: { code: "service.unavailable", message: "Unavailable" } }, { status: 503 });
    window.location.hash = "#/inventaris/matahari-lenyap_id_short_std/1.0";
    render(<App />);
    expect(await screen.findByText("service.unavailable")).toBeTruthy();
    expect(screen.queryByText(/Video arsip dari katalog Git lama/)).toBeNull();
    replies[path] = {
      video_id: "matahari-lenyap_id_short_std",
      owner: "studio",
      shadow: true,
      editorial_status: "in_review",
      video_revision: 1,
      gates: [{ gate: "script_review", video_revision: 1, status: "pending", decided_by: null, reason: null }],
      tasks: [],
      production: null,
    };
    fireEvent.click(screen.getByRole("button", { name: "Coba lagi" }));
    expect(await screen.findByText(/Video shadow/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Buka di Studio" }).getAttribute("href")).toBe(
      "#/studio/matahari-lenyap_id_short_std",
    );
  });

  it("follows a Git Video's production on the Video page", async () => {
    window.location.hash = "#/inventaris/video/fractal-pola-alam_id_short_std";
    render(<App />);
    expect(await screen.findByText(/Video sudah terbit/)).toBeTruthy();
    expect(screen.getByText(/menu QC & Approval/)).toBeTruthy();
  });
});
