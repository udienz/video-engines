import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openSession } from "../../api/client";
import { setLocale } from "../preferences";
import { ZernioConnect, ZERNIO_RETURN_HASH } from "./zernioConnect";

type Reply = { status?: number; body?: unknown };
type Call = { destination?: string | null; method: string; path: string; body?: unknown; headers: Record<string, string>; credentials?: string };

const destinations = [
  { id: "dest-tt", label: "TikTok Brand", brand_id: "brand-1", platform: "tiktok" },
  { id: "dest-tt2", label: "TikTok Brand Dua", brand_id: "brand-2", platform: "tiktok" },
];

let calls: Call[] = [];
let routes: Record<string, Reply | ((call: Call) => Reply | Promise<Reply>)>;

function json(body: unknown, status = 200) {
  if (status === 204) return new Response(null, { status });
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setRoutes(next: Record<string, Reply | ((call: Call) => Reply | Promise<Reply>)>) {
  routes = {
    "GET /api/v1/owner/session": { body: { csrf_token: "csrf-test-token" } },
    "GET /api/v1/owner/zernio/credential": { body: { configured: true, updated_at: null } },
    "GET /api/v1/owner/zernio/status": { body: { bindings: [], send_enabled: false } },
    "GET /api/v1/owner/zernio/oauth/status": { body: { status: "none" } },
    ...next,
  };
}

beforeEach(async () => {
  setLocale("id");
  calls = [];
  window.sessionStorage.clear();
  window.location.hash = "#/pengaturan/publikasi";
  setRoutes({});
  vi.stubGlobal("fetch", async (request: Request | string, init?: RequestInit) => {
    const url = typeof request === "string" ? new URL(request, "https://ui.test") : new URL(request.url);
    const method = typeof request === "string" ? (init?.method ?? "GET") : request.method;
    const headers = (init?.headers ?? {}) as Record<string, string>;
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const call: Call = { destination: url.searchParams.get("destination_id"), method, path: url.pathname, body, headers, credentials: init?.credentials };
    calls.push(call);
    const route = routes[`${method} ${url.pathname}`];
    if (route === undefined) return json({ error: { code: "not_mocked", message: "unexpected" } }, 500);
    const reply = typeof route === "function" ? await route(call) : route;
    return json(reply.body ?? null, reply.status ?? 200);
  });
  await openSession();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.location.hash = "";
  setLocale("id");
});

describe("ZernioConnect (Z6.1)", () => {
  it("stores the API key write-only with CSRF on same-origin requests and never reads it back", async () => {
    let configured = false;
    setRoutes({
      "GET /api/v1/owner/zernio/credential": () => ({
        body: { configured, updated_at: configured ? "2026-12-30T08:00:00Z" : null },
      }),
      "PUT /api/v1/owner/zernio/credential": () => {
        configured = true;
        return { status: 204 };
      },
      "DELETE /api/v1/owner/zernio/credential": () => {
        configured = false;
        return { status: 204 };
      },
    });
    render(<ZernioConnect destinations={destinations} />);
    await screen.findByText("API key belum tersimpan.");
    const link = screen.getByRole("link", { name: "Buka API keys Zernio" });
    expect(link.getAttribute("href")).toBe("https://zernio.com/dashboard/api-keys");
    const input = screen.getByLabelText("API key Zernio (hanya tulis)") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.autocomplete).toBe("off");
    fireEvent.change(input, { target: { value: "sk-secret-value" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan API key" }));
    await screen.findByText(/tidak dapat dibaca kembali/);
    const put = calls.find((call) => call.method === "PUT");
    expect(put?.path).toBe("/api/v1/owner/zernio/credential");
    expect(put?.body).toEqual({ value: "sk-secret-value" });
    expect(put?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    expect(put?.credentials).toBe("same-origin");
    expect(input.value).toBe("");
    expect(screen.queryByText(/sk-secret-value/)).toBeNull();
    expect(window.localStorage.length).toBe(0);
    expect(calls.every((call) => call.method !== "GET" || !call.path.endsWith("/credential") || call.body === undefined)).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Hapus API key" }));
    await screen.findByText("API key belum tersimpan.");
    const del = calls.find((call) => call.method === "DELETE");
    expect(del?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
  });

  it("checks connection read-only, shows verified profiles and accounts, binds explicitly and reports conflicts", async () => {
    let attempt = 0;
    setRoutes({
      "GET /api/v1/owner/zernio/profiles/check": () => ({
        body: {
          key_configured: true,
          profiles: [{ id: "prof-1", name: "Brand Satu", timezone: "Asia/Jakarta" }],
          accounts: [
            { id: "acc-1", profile_id: "prof-1", username: "brand_satu", connection_valid: true, send_ready: true },
            { id: "acc-2", profile_id: "prof-1", username: "brand_dua", connection_valid: true, send_ready: false },
          ],
          selection_required: true,
        },
      }),
      "POST /api/v1/owner/zernio/destinations/dest-tt/binding": () => {
        attempt += 1;
        if (attempt === 1) return { body: { binding: { destination_id: "dest-tt", profile_id: "prof-1", account_id: "acc-1", connection_id: "conn-1" } } };
        return { status: 409, body: { error: { code: "zernio.binding_already_used", message: "Account already used" } } };
      },
    });
    render(<ZernioConnect destinations={destinations} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    await screen.findByText(/Pilihan akun ambigu/);
    expect(calls.filter((call) => call.path.endsWith("/profiles/check")).every((call) => call.method === "GET")).toBe(true);
    expect(screen.getByText(/@brand_satu/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sambungkan TikTok" })).toBeNull();
    expect(calls.some((call) => call.path.endsWith("/connect"))).toBe(false);
    const groups = screen.getAllByRole("group", { name: /Akun TikTok @/ });
    expect(groups.length).toBe(2);
    fireEvent.click(within(groups[0]).getByRole("button", { name: "Gunakan akun ini" }));
    await screen.findByText(/diikat ke destinasi/);
    const first = calls.find((call) => call.path.endsWith("/destinations/dest-tt/binding"));
    expect(first?.body).toEqual({ profile_id: "prof-1", account_id: "acc-1" });
    await waitFor(() => expect(screen.getAllByRole("group", { name: /Akun TikTok @/ }).length).toBe(2));
    fireEvent.click(within(screen.getAllByRole("group", { name: /Akun TikTok @/ })[1]).getByRole("button", { name: "Gunakan akun ini" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("zernio.binding_already_used");
    expect(alert.textContent).toContain("Konflik binding");
    const binds = calls.filter((call) => call.path.endsWith("/binding"));
    expect(binds[1]?.body).toEqual({ profile_id: "prof-1", account_id: "acc-2" });
    expect(binds[1]?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
  });

  it("starts a first connection with the chosen profile and recovers after account selection", async () => {
    const navigate = vi.fn();
    setRoutes({
      "GET /api/v1/owner/zernio/profiles/check": {
        body: { key_configured: true, profiles: [{ id: "p1", name: "Studio" }, { id: "p2", name: "Team" }], accounts: [] },
      },
      "POST /api/v1/owner/zernio/destinations/dest-tt/connect": (call: Call) => ({
        body:
          (call.body as { action?: string }).action === "reconnect"
            ? { status: "awaiting_authorization" }
            : { status: "awaiting_authorization", auth_url: "https://zernio.com/oauth/start?state=x" },
      }),
      "POST /api/v1/owner/zernio/oauth/recheck": {
        body: { status: "connected", destination_id: "dest-tt", connection_valid: true },
      },
    });
    const first = render(<ZernioConnect destinations={destinations} onNavigate={navigate} />);
    await screen.findByText(/tidak dapat dibaca kembali/);
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    await screen.findAllByText(/Team/);
    fireEvent.click(screen.getAllByRole("button", { name: "Sambungkan TikTok" })[1]);
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("https://zernio.com/oauth/start?state=x"));
    expect(window.sessionStorage.getItem(ZERNIO_RETURN_HASH)).toBe("#/pengaturan/publikasi");
    const connectCall = calls.find((call) => call.path.endsWith("/dest-tt/connect"));
    expect(connectCall?.body).toEqual({ action: "connect", profile_id: "p2" });
    expect(connectCall?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    first.unmount();

    routes["GET /api/v1/owner/zernio/oauth/status"] = { body: { status: "awaiting_selection", destination_id: "dest-tt" } };
    routes["GET /api/v1/owner/zernio/profiles/check"] = {
      body: {
        profiles: [{ id: "p2", name: "Team" }],
        accounts: [{ id: "a2", username: "team", profile_id: "p2", connection_valid: true }],
      },
    };
    window.location.hash = "#/";
    render(<ZernioConnect destinations={destinations} />);
    await waitFor(() => expect(window.location.hash).toBe("#/pengaturan/publikasi"));
    await screen.findByText(/pemilihan akun eksplisit/);
    const recheck = screen.getByRole("button", { name: "Periksa lagi" });
    fireEvent.click(recheck);
    await waitFor(() => expect(calls.some((call) => call.method === "POST" && call.path.endsWith("/oauth/recheck"))).toBe(true));
    const recheckCall = calls.find((call) => call.path.endsWith("/oauth/recheck"));
    expect(recheckCall?.body).toEqual({ destination_id: "dest-tt" });
    expect(recheckCall?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    await screen.findByRole("button", { name: "Gunakan akun ini" });
    expect(screen.queryByText(/pemilihan akun eksplisit/)).toBeNull();
    expect(calls.filter((call) => call.path.endsWith("/connect"))).toHaveLength(1);
  });

  it.each([
    ["id", "Otorisasi TikTok dibatalkan", "pembayaran diperlukan"],
    ["en", "TikTok authorization was cancelled", "payment required"],
  ] as const)("scopes cancellation and billing feedback by destination in %s", async (locale, denied, payment) => {
    setLocale(locale);
    setRoutes({
      "GET /api/v1/owner/zernio/oauth/status": (call) => ({
        body: {
          destination_id: call.destination, status: "blocked", message: "private message",
          code: call.destination === "dest-tt" ? "zernio.oauth.oauth_denied" : "zernio.payment_required",
        },
      }),
    });
    const view = render(<ZernioConnect destinations={[]} />);
    view.rerender(<ZernioConnect destinations={destinations} />);
    expect((await screen.findByRole("alert")).textContent).toContain(denied);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "dest-tt2" } });
    expect((await screen.findByRole("alert")).textContent).toContain(payment);
    expect(screen.queryByText(/private message/)).toBeNull();
    expect(calls.filter((call) => call.path.endsWith("/oauth/status")).map((call) => call.destination))
      .toEqual(["dest-tt", "dest-tt2"]);
  });

  it("offers reconnect without sending an account id and separates 401, 403 and 402 errors", async () => {
    setRoutes({
      "GET /api/v1/owner/zernio/status": {
        body: {
          bindings: [{ destination_id: "dest-tt", brand_id: "brand-1", profile_id: "prof-1", account_id: "acc-1", connection_id: "conn-1" }],
          send_enabled: false,
        },
      },
      "GET /api/v1/owner/zernio/profiles/check": {
        body: {
          key_configured: true,
          profiles: [{ id: "prof-1", name: "Brand Satu" }],
          accounts: [{ id: "acc-1", profile_id: "prof-1", username: "brand_satu", connection_valid: false, needs_reconnection: true }],
          binding: { destination_id: "dest-tt", profile_id: "prof-1", account_id: "acc-1" },
          binding_valid: false,
        },
      },
      "POST /api/v1/owner/zernio/oauth/recheck": { body: { status: "connected", connection_valid: true, send_ready: true } },
    });
    render(<ZernioConnect destinations={destinations} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    const reconnect = await screen.findByRole("button", { name: "Sambungkan ulang" });
    fireEvent.click(reconnect);
    await waitFor(() => expect(calls.some((call) => call.path.endsWith("/dest-tt/connect"))).toBe(true));
    const connectCall = calls.find((call) => call.path.endsWith("/dest-tt/connect"));
    expect(connectCall?.body).toEqual({ action: "reconnect" });
    expect(JSON.stringify(connectCall?.body)).not.toContain("reconnectAccountId");
    expect(JSON.stringify(connectCall?.body)).not.toContain("acc-1");

    const checkCalls = { count: 0 };
    setRoutes({
      "GET /api/v1/owner/zernio/profiles/check": () => {
        checkCalls.count += 1;
        if (checkCalls.count === 1) return { status: 401, body: { error: { code: "unauthorized", message: "bad key" } } };
        if (checkCalls.count === 2) return { status: 403, body: { error: { code: "forbidden", message: "no scope" } } };
        return { status: 402, body: { error: { code: "zernio.payment_required", message: "pay" } } };
      },
    });
    const button = () => screen.getByRole("button", { name: "Periksa koneksi" });
    fireEvent.click(button());
    expect((await screen.findByRole("alert")).textContent).toContain("Akses ditolak (401)");
    await waitFor(() => expect(button().hasAttribute("disabled")).toBe(false));
    fireEvent.click(button());
    expect((await screen.findByRole("alert")).textContent).toContain("Akses ditolak (403)");
    await waitFor(() => expect(button().hasAttribute("disabled")).toBe(false));
    fireEvent.click(button());
    expect((await screen.findByRole("alert")).textContent).toContain("pembayaran diperlukan (HTTP 402)");
    expect(screen.queryByText(/Akses ditolak/)).toBeNull();
  });

  it("creates a profile only on explicit click, disables while running, and ignores stale destination data", async () => {
    const releaseRef: { current: ((value: Reply) => void) | null } = { current: null };
    setRoutes({
      "GET /api/v1/owner/zernio/profiles/check": { body: { key_configured: true, profiles: [], accounts: [] } },
      "POST /api/v1/owner/zernio/profiles": () =>
        new Promise<Reply>((resolve) => {
          releaseRef.current = resolve;
        }),
    });
    render(<ZernioConnect destinations={destinations} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    await screen.findByText("Profil Zernio terpisah");
    const nameInput = screen.getByLabelText("Nama profil Zernio baru");
    fireEvent.change(nameInput, { target: { value: "Studio" } });
    const create = screen.getByRole("button", { name: "Buat profil terpisah" }) as HTMLButtonElement;
    fireEvent.click(create);
    await waitFor(() => expect(create.disabled).toBe(true));
    fireEvent.click(create);
    const posts = calls.filter((call) => call.method === "POST" && call.path.endsWith("/profiles"));
    expect(posts.length).toBe(1);
    expect(posts[0]?.body).toEqual({ name: "Studio" });
    expect(posts[0]?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    releaseRef.current?.({ body: { id: "prof-new", name: "Studio" } });
    await screen.findByText(/Profil Zernio Studio dibuat/);
    expect(calls.filter((call) => call.method === "POST" && call.path.endsWith("/profiles")).length).toBe(1);
  });

  it("locks actions while running and clears check data when switching destination", async () => {
    const releaseCheck: { current: ((value: Reply) => void) | null } = { current: null };
    let pending = false;
    setRoutes({
      "GET /api/v1/owner/zernio/profiles/check": () => {
        if (pending) {
          return new Promise<Reply>((resolve) => {
            releaseCheck.current = resolve;
          });
        }
        return {
          body: {
            key_configured: true,
            profiles: [{ id: "prof-tt", name: "TT Satu" }],
            accounts: [{ id: "acc-tt", profile_id: "prof-tt", username: "tt_satu", connection_valid: true }],
          },
        };
      },
    });
    render(<ZernioConnect destinations={destinations} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    await screen.findByText(/@tt_satu/);
    const select = screen.getByLabelText("Destinasi brand TikTok") as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "dest-tt2" } });
    expect(screen.queryByText(/@tt_satu/)).toBeNull();
    pending = true;
    fireEvent.click(screen.getByRole("button", { name: "Periksa koneksi" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(true));
    expect((screen.getByLabelText("Destinasi brand TikTok") as HTMLSelectElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Sambungkan TikTok" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Hapus API key" }) as HTMLButtonElement).disabled).toBe(true);
    const last = calls[calls.length - 1];
    expect(last?.path).toBe("/api/v1/owner/zernio/profiles/check");
    releaseCheck.current?.({ body: { key_configured: true, profiles: [], accounts: [] } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Periksa koneksi" }).hasAttribute("disabled")).toBe(false));
  });

  it("renders EN copy for the connect flow", async () => {
    setLocale("en");
    setRoutes({
      "GET /api/v1/owner/zernio/credential": { body: { configured: false } },
      "GET /api/v1/owner/zernio/profiles/check": { body: { key_configured: true, profiles: [], accounts: [] } },
    });
    render(<ZernioConnect destinations={destinations} />);
    await screen.findByText("API key not stored yet.");
    expect(screen.getByRole("link", { name: "Open Zernio API keys" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check connection" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "TikTok connection (Zernio)" })).toBeTruthy();
  });
});
