import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLocale } from "../preferences";
import { PublishingAccounts } from "./PublishingAccounts";

let sent: { method: string; path: string }[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  setLocale("id");
  sent = [];
  const replies: Record<string, unknown> = {
    "GET /api/v1/owner/publishing-accounts": [
      {
        id: "tiktok_lama",
        platform: "tiktok",
        label: "TikTok Lama",
        state: "ready",
        remote_id: "tt-1",
        handle: "lama",
        permissions: { public: true, draft: true },
        destinations: [],
        token_expires_at: "2027-01-01T00:00:00Z",
        verified_at: "2026-12-01T00:00:00Z",
      },
      {
        id: "ig_1",
        platform: "instagram",
        label: "Instagram",
        state: "ready",
        remote_id: "ig-1",
        handle: "brand",
        permissions: {},
        destinations: ["dest-ig"],
        token_expires_at: null,
        verified_at: "2026-12-01T00:00:00Z",
      },
    ],
    "GET /api/v1/owner/production-options": {
      account_platforms: ["instagram", "tiktok"],
      caption_max_chars: 2200,
      image_strategies: [],
      languages: ["id"],
      nfe_default: 1,
      nfe_max: 4,
      nfe_min: 1,
      publishing_platforms: ["youtube", "instagram", "tiktok"],
      renderers: [],
      thumb_offset_max_ms: 10000,
      thumb_offset_min_ms: 0,
      voice_engines: [],
    },
    "GET /api/v1/owner/destinations": [
      {
        id: "dest-tt",
        brand_id: "brand-1",
        platform: "tiktok",
        label: "TikTok Brand",
        enabled: true,
        readiness: "ready",
        account_id: null,
        auto_private: false,
        credential_updated_at: null,
        defaults: {},
      },
    ],
  };
  vi.stubGlobal("fetch", async (request: Request | string, init?: RequestInit) => {
    const url =
      typeof request === "string" ? new URL(request, "https://ui.test") : new URL(request.url);
    const method = typeof request === "string" ? (init?.method ?? "GET") : request.method;
    sent.push({ method, path: url.pathname });
    const key = `${method} ${url.pathname}`;
    const reply = replies[key];
    if (reply === undefined) {
      return json({ error: { code: "auth.unauthorized", message: "Sign in" } }, 401);
    }
    return json(reply);
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  setLocale("id");
});

describe("PublishingAccounts (Z6)", () => {
  it("shows legacy native TikTok as disabled without connect/check buttons and keeps Zernio as the only automatic option", async () => {
    render(<PublishingAccounts />);

    const nativeCard = await screen.findByRole("article", { name: "Akun tiktok_lama" });
    expect(
      within(nativeCard).getByText("TikTok native dinonaktifkan sementara"),
    ).toBeTruthy();
    expect(within(nativeCard).queryByRole("button", { name: /Sambungkan/ })).toBeNull();
    expect(within(nativeCard).queryByRole("button", { name: /Periksa/ })).toBeNull();

    const igCard = screen.getByRole("article", { name: "Akun ig_1" });
    expect(within(igCard).getByRole("button", { name: "Sambungkan akun ig_1" })).toBeTruthy();
    expect(within(igCard).getByRole("button", { name: "Periksa akun ig_1" })).toBeTruthy();

    const platform = screen.getByLabelText("Platform") as HTMLSelectElement;
    const choices = Array.from(platform.options).map((option) => option.textContent);
    expect(choices).toContain("Instagram Reels");
    expect(choices).not.toContain("TikTok");

    const panel = screen.getByRole("region", { name: "Koneksi TikTok (Zernio)" });
    expect(within(panel).getByText(/Zernio adalah satu-satunya opsi koneksi otomatis TikTok/)).toBeTruthy();
    expect(sent.every((call) => call.method === "GET")).toBe(true);
  });

  it("offers EN copy for the native block and the Zernio panel", async () => {
    setLocale("en");
    render(<PublishingAccounts />);
    const nativeCard = await screen.findByRole("article", { name: "Account tiktok_lama" });
    expect(within(nativeCard).getByText("Native TikTok is temporarily disabled")).toBeTruthy();
    const panel = screen.getByRole("region", { name: "TikTok connection (Zernio)" });
    expect(within(panel).getByText("Provider: Zernio")).toBeTruthy();
    expect(within(panel).getByText("Not connected to Zernio yet.")).toBeTruthy();
  });
});
