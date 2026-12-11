import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { diffLines } from "./studioDiff";

const VIDEO = "api-lilin_id_short_std";
const PRESET = {
  preset_key: "science-short",
  title: "Science Short",
  brand_id: "sains",
  format: "short",
  defaults: { gate_policy: "assisted" },
};

const detail = (over: Record<string, unknown> = {}) => ({
  video_id: VIDEO,
  title: "Api lilin",
  family_slug: "api-lilin",
  topic_id: "TOP-API-001",
  preset_key: "science-short",
  language: "id-ID",
  mode: "assisted",
  editorial_status: "in_review",
  video_revision: 1,
  next_package_seq: 1,
  input: { request_id: "r1", input_type: "brief", input_text: "Kenapa api lilin?", created_at: "2026-12-11T01:00:00Z" },
  gates: [{ gate: "script_review", video_revision: 1, status: "pending", decided_by: null, reason: null }],
  tasks: [],
  documents: [{ path: `videos/${VIDEO}/deliverable.md`, kind: "deliverable", version: 2 }],
  assets: [],
  production: null,
  ...over,
});

let replies: Record<string, unknown> = {};
let posts: { path: string; headers: Headers; body: unknown }[] = [];

beforeEach(() => {
  posts = [];
  replies = {
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t" },
    "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
    "GET /api/v1/owner/studio/presets": [PRESET],
    "POST /api/v1/owner/studio/requests": { request_id: "r1", status: "accepted", video_id: null, replayed: false },
    [`GET /api/v1/owner/studio/videos/${VIDEO}`]: detail(),
    [`GET /api/v1/owner/studio/videos/${VIDEO}/document`]: {
      path: `videos/${VIDEO}/deliverable.md`,
      kind: "deliverable",
      version: 2,
      body: "Api lilin bulat.",
      versions: [
        { version: 2, created_by: "agent", created_at: "2026-12-11T02:00:00Z" },
        { version: 1, created_by: "agent", created_at: "2026-12-11T01:00:00Z" },
      ],
    },
    [`POST /api/v1/owner/studio/videos/${VIDEO}/gates/script_review`]: { video_id: VIDEO, editorial_status: "approved" },
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    const path = new URL(request.url).pathname;
    if (request.method === "POST") posts.push({ path, headers: request.headers, body: await request.clone().json() });
    const reply = replies[`${request.method} ${path}`];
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

describe("Buat Video", () => {
  it("changes the label and help text with the input type", async () => {
    window.location.hash = "#/studio/baru";
    render(<App />);
    expect(await screen.findByLabelText("Brief video")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Jenis masukan"), { target: { value: "raw_script" } });
    expect(screen.getByLabelText("Naskah mentah")).toBeTruthy();
    expect(screen.getByText(/Tempel naskah yang sudah ada/)).toBeTruthy();
  });

  it("sends one Idempotency-Key for a double click", async () => {
    window.location.hash = "#/studio/baru";
    render(<App />);
    const box = await screen.findByLabelText("Brief video");
    fireEvent.change(box, { target: { value: "Kenapa langit biru?" } });
    const form = box.closest("form") as HTMLFormElement;
    fireEvent.submit(form);
    fireEvent.submit(form);
    await waitFor(() => expect(screen.getByText("Permintaan diterima")).toBeTruthy());
    const sent = posts.filter((p) => p.path === "/api/v1/owner/studio/requests");
    expect(sent).toHaveLength(1);
    expect(sent[0].headers.get("idempotency-key")).toMatch(/^ui-/);
    expect(sent[0].body).toMatchObject({ input_type: "brief", preset_key: "science-short", mode: "assisted" });
  });
});

describe("Detail Video", () => {
  it("shows the script gate only while it waits, and approving posts the decision", async () => {
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Setujui naskah" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/gates/script_review"))?.body).toEqual({ decision: "approve", notes: null }),
    );
  });

  it("asks for notes before it requests changes", async () => {
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Minta revisi" }));
    const notes = screen.getByLabelText("Apa yang perlu diubah?") as HTMLTextAreaElement;
    expect(notes.required).toBe(true);
  });

  it("hides the gate when nothing waits for the owner", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      editorial_status: "approved",
      gates: [{ gate: "script_review", video_revision: 1, status: "approved", decided_by: "owner", reason: null }],
    });
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    await screen.findByRole("heading", { name: "Api lilin" });
    expect(screen.queryByRole("button", { name: "Setujui naskah" })).toBeNull();
  });
});

describe("diffLines", () => {
  it("marks added and removed lines and keeps the common ones", () => {
    expect(diffLines("a\nb\nc", "a\nx\nc")).toEqual([
      { kind: "same", text: "a" },
      { kind: "del", text: "b" },
      { kind: "add", text: "x" },
      { kind: "same", text: "c" },
    ]);
  });
});
