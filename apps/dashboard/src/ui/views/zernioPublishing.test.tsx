import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLocale } from "../preferences";
import {
  PublishingAccounts,
  ZernioTikTokPanel,
  type ZernioPanelState,
} from "./PublishingAccounts";

let sent: { method: string; path: string }[] = [];
let calls = 0;

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  setLocale("id");
  sent = [];
  calls = 0;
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
    calls += 1;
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

const profiles: NonNullable<ZernioPanelState["profiles"]> = [
  {
    profile_id: "prof-1",
    profile_name: "Brand Satu",
    timezone: "Asia/Jakarta",
    accounts: [
      {
        account_id: "acc-1",
        username: "brand_satu",
        display_name: "Brand Satu",
        status: "active",
        connection_valid: true,
        send_ready: true,
        sending_active: false,
      },
      {
        account_id: "acc-2",
        username: "brand_dua",
        display_name: "Brand Dua",
        status: "active",
        connection_valid: true,
        send_ready: false,
        sending_active: false,
      },
    ],
  },
];

const destinations = [
  { id: "dest-tt", label: "TikTok Brand", brand_id: "brand-1", platform: "tiktok" },
];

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

describe("ZernioTikTokPanel (Z6)", () => {
  it("keeps the API key masked, never reads it back, never stores it, and sends no network call", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const save = vi.fn();
    render(
      <ZernioTikTokPanel state={{ api_key_stored: false }} onSaveApiKey={save} destinations={destinations} />,
    );
    const keyInput = screen.getByLabelText("API key Zernio (bertopeng)") as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    expect(keyInput.autocomplete).toBe("off");
    fireEvent.change(keyInput, { target: { value: "sk-secret-value" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan API key" }));
    expect(save).toHaveBeenCalledWith("sk-secret-value");
    expect(keyInput.value).toBe("");
    expect(screen.queryByText(/sk-secret-value/)).toBeNull();
    expect(window.localStorage.length).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/tidak ada permintaan jaringan yang dikirim/)).toBeTruthy();
    expect(sent.length).toBe(0);
  });

  it("distinguishes not connected, connected, send-ready and active sending without enabling sending", () => {
    const { rerender } = render(<ZernioTikTokPanel state={{}} destinations={destinations} />);
    expect(screen.getByText(/Status koneksi: Belum terhubung/)).toBeTruthy();
    expect(screen.getByText("Koneksi belum valid")).toBeTruthy();
    expect(screen.getByText("Belum siap kirim")).toBeTruthy();
    expect(screen.getByText("Pengiriman nonaktif")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Aktifkan|Post|Kirim sekarang/ })).toBeNull();

    rerender(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles,
          connection_valid: true,
          send_ready: false,
          sending_active: false,
          billing: "ok",
        }}
        destinations={destinations}
      />,
    );
    expect(screen.getByText("Koneksi valid")).toBeTruthy();
    expect(screen.getByText(/Status koneksi: Terhubung/)).toBeTruthy();
    expect(screen.getByText("Belum siap kirim")).toBeTruthy();
    expect(screen.getByText(/Akun terhubung tetapi belum siap kirim/)).toBeTruthy();

    rerender(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles,
          connection_valid: true,
          send_ready: true,
          sending_active: false,
          billing: "ok",
        }}
        destinations={destinations}
      />,
    );
    expect(screen.getByText("Siap kirim")).toBeTruthy();
    expect(screen.getByText(/Status koneksi: Siap publikasi/)).toBeTruthy();

    rerender(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles,
          connection_valid: true,
          send_ready: true,
          sending_active: true,
          billing: "ok",
        }}
        destinations={destinations}
      />,
    );
    expect(screen.getByText("Pengiriman aktif")).toBeTruthy();
    expect(screen.getByText("Status koneksi: Pengiriman aktif")).toBeTruthy();
    expect(screen.getByText("UI ini tidak menyalakan pengiriman dan tidak membuat post.")).toBeTruthy();
  });

  it("keeps 401, 403 and 402 separate and never turns access errors into an empty list", () => {
    const { rerender } = render(
      <ZernioTikTokPanel
        state={{ checked: true, profiles: [], error: { status: 401, code: "unauthorized" } }}
      />,
    );
    expect(screen.getByText(/Akses ditolak \(401\)/)).toBeTruthy();
    expect(screen.queryByText(/Belum ada profil Zernio yang terlihat/)).toBeNull();
    expect(screen.queryByText("Belum terhubung ke Zernio.")).toBeNull();

    rerender(
      <ZernioTikTokPanel
        state={{ checked: true, profiles: [], error: { status: 403, code: "forbidden" } }}
      />,
    );
    expect(screen.getByText(/Akses ditolak \(403\)/)).toBeTruthy();
    expect(screen.queryByText(/Belum ada profil Zernio yang terlihat/)).toBeNull();

    rerender(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles: [],
          billing: "payment_required",
          error: { status: 402, code: "payment_required" },
        }}
      />,
    );
    expect(screen.getByText(/pembayaran diperlukan \(HTTP 402\)/)).toBeTruthy();
    expect(screen.queryByText(/Akses ditolak/)).toBeNull();
    expect(screen.queryByText(/Belum ada profil Zernio yang terlihat/)).toBeNull();
  });

  it("asks the owner to choose ambiguous profiles and accounts instead of preselecting one", () => {
    render(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles: [
            profiles[0],
            {
              profile_id: "prof-2",
              profile_name: "Brand Dua",
              accounts: [{ account_id: "acc-9", username: "brand_dua", send_ready: true }],
            },
          ],
        }}
        destinations={destinations}
      />,
    );
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.length).toBeGreaterThan(1);
    expect(radios.every((radio) => !radio.checked)).toBe(true);
    expect(screen.getByText("Beberapa profil terdeteksi; pilih satu profil.")).toBeTruthy();
    expect(
      screen.getByText(/Pilihan ambigu: owner harus memilih akun terverifikasi/),
    ).toBeTruthy();
    expect(screen.queryByText(/Identitas akun:/)).toBeNull();
  });

  it("maps a verified account only to an explicit brand destination and never calls the network", () => {
    const bind = vi.fn();
    render(
      <ZernioTikTokPanel
        state={{ checked: true, profiles, connection_valid: true, send_ready: true }}
        destinations={destinations}
        onBind={bind}
      />,
    );
    const destination = screen.getByLabelText("Destinasi brand TikTok") as HTMLSelectElement;
    const account = screen.getByLabelText("Akun terverifikasi untuk destinasi") as HTMLSelectElement;
    const button = screen.getByRole("button", { name: "Simpan pemetaan" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.change(destination, { target: { value: "dest-tt" } });
    fireEvent.change(account, { target: { value: "prof-1::acc-1" } });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(bind).toHaveBeenCalledWith("dest-tt", "prof-1", "acc-1");
    expect(calls).toBe(0);
  });

  it("renders EN copy for the Zernio-only option and read-only controls", () => {
    setLocale("en");
    render(
      <ZernioTikTokPanel
        state={{
          checked: true,
          profiles,
          connection_valid: true,
          send_ready: false,
          billing: "ok",
        }}
        destinations={destinations}
      />,
    );
    expect(screen.getByRole("region", { name: "TikTok connection (Zernio)" })).toBeTruthy();
    expect(screen.getByText("Provider: Zernio")).toBeTruthy();
    expect(screen.getByText("Connection valid")).toBeTruthy();
    expect(screen.getByText("Not ready to send")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check connection" })).toBeTruthy();
  });

  it("keeps labelled controls usable at mobile and desktop widths", () => {
    const originalWidth = window.innerWidth;
    try {
      window.innerWidth = 390;
      window.dispatchEvent(new Event("resize"));
      const { unmount } = render(
        <ZernioTikTokPanel
          state={{ checked: true, profiles, connection_valid: true, send_ready: true }}
          destinations={destinations}
        />,
      );
      expect(screen.getByLabelText("API key Zernio (bertopeng)")).toBeTruthy();
      expect(screen.getAllByRole("radio").length).toBeGreaterThan(0);
      expect(screen.getByRole("button", { name: "Periksa koneksi" })).toBeTruthy();
      unmount();

      window.innerWidth = 1440;
      window.dispatchEvent(new Event("resize"));
      render(
        <ZernioTikTokPanel
          state={{ checked: true, profiles, connection_valid: true, send_ready: true }}
          destinations={destinations}
        />,
      );
      expect(screen.getByLabelText("Destinasi brand TikTok")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Periksa koneksi" })).toBeTruthy();
    } finally {
      window.innerWidth = originalWidth;
    }
  });
});
