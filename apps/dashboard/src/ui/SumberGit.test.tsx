import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../api/client";
import { App } from "./App";

const SOURCE: Schemas["SourceOut"] = {
  id: "44444444-4444-4444-4444-444444444444",
  name: "video-editorial",
  url: "https://github.com/udienz/video-editorial.git",
  branch: "main",
  layout: "video_editorial",
  enabled: true,
  interval_seconds: 21600,
  host_keys: null,
  next_run_at: null,
  sync_requested_at: null,
  credential: null,
  last_run: null,
};

let sent: { method: string; path: string; csrf: string | null; body: string }[] = [];

beforeEach(() => {
  sent = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const path = new URL(request.url).pathname;
    sent.push({
      method: request.method,
      path,
      csrf: request.headers.get("X-CSRF-Token"),
      body: request.method === "GET" ? "" : await request.text(),
    });
    const replies: Record<string, unknown> = {
      "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "tok" },
      "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
      "GET /api/v1/owner/inventory/sources": [SOURCE],
    };
    const reply = replies[`${request.method} ${path}`];
    if (reply === undefined && request.method === "PUT") return new Response(null, { status: 204 });
    if (reply === undefined) return new Response("{}", { status: 404 });
    return new Response(JSON.stringify(reply), { headers: { "content-type": "application/json" } });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("Sumber Git", () => {
  it("lists a source and says that no credential is stored", async () => {
    window.location.hash = "#/sumber-git";
    render(<App />);
    expect(await screen.findByText("video-editorial")).toBeTruthy();
    expect(screen.getByText(/Belum diisi/)).toBeTruthy();
    expect(screen.getByText("Tiap 6 jam")).toBeTruthy();
  });

  it("sends a token once, with the CSRF header, and clears the field", async () => {
    window.location.hash = "#/sumber-git";
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /Kredensial/ }));
    const field = (await screen.findByLabelText("Token akses")) as HTMLInputElement;
    fireEvent.change(field, { target: { value: "ghp_secret-value" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan kredensial" }));

    await waitFor(() => expect(sent.some((r) => r.method === "PUT")).toBe(true));
    const put = sent.find((r) => r.method === "PUT")!;
    expect(put.path).toBe(`/api/v1/owner/inventory/sources/${SOURCE.id}/credential`);
    expect(put.csrf).toBe("tok");
    expect(JSON.parse(put.body)).toMatchObject({ kind: "https_token", value: "ghp_secret-value" });
    await waitFor(() => expect(field.value).toBe(""));
    expect(document.body.textContent).not.toContain("ghp_secret-value");
  });
});
