import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../api/client";
import { setLocale } from "../preferences";
import { StudioVisuals } from "../views/StudioVisuals";
import { gateText } from "./api";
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
let patched: unknown[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  sent = [];
  patched = [];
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
    if (["PATCH", "PUT"].includes(method) && typeof request !== "string") patched.push(await request.clone().json());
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
  it("says that a drawing was refused instead of calling its scene covered", async () => {
    const drawing = (id: string, demand_state: string, demand_reason: string | null) => ({
      requirement_key: `vector-${id}`,
      concept: `Rantai ${id}`,
      category: "vector-portrait",
      scene_ids: [id.toUpperCase()],
      required: false,
      source: "scenes",
      resolution: "made",
      resolution_reason: "its scenes have their own drawing or picture",
      demand_id: DEMAND,
      demand_state,
      demand_reason,
    });
    replies["GET /api/v1/owner/visual-assets/videos/telur/visual-requirements"] = {
      video_revision: 1,
      requirements: [drawing("s7", "open", "model_generation_failed"), drawing("s8", "satisfied", null)],
      bindings: [],
      blocked: [],
      ready: true,
    };
    render(<StudioVisuals videoId="telur" />);

    expect(await screen.findByText("1 kebutuhan visual belum dibuat")).toBeTruthy();
    const row = (id: string) => screen.getByText(`vector-${id}`).closest("tr")?.textContent;
    expect(row("s7")).toContain("Belum dibuat");
    expect(row("s7")).toContain("ditolak; scene memakai gambar");
    expect(row("s7")).not.toContain("punya gambar sendiri");
    expect(row("s8")).toContain("Digambar di scene");
  });

  it("counts what the API reports and names the gate that holds work back", async () => {
    render(<VisualAssets route={["visual-assets"]} />);

    expect(await screen.findByText("Menunggu tinjauan")).toBeTruthy();
    expect(screen.getByText("Produksi sedang berjalan; pekerjaan ditunda")).toBeTruthy();
    const assets = screen.getByText("Aset").closest("li");
    expect(assets?.textContent).toBe("Aset7");
  });

  it("says how much memory is missing when the machine is short of it", () => {
    const detail = { mem_available_bytes: 1.2 * 1024 ** 3, mem_required_bytes: 2 * 1024 ** 3 };
    const [text, tone] = gateText({ ok: false, code: "resource.memory_low", detail });
    expect(tone).toBe("warn");
    expect(text).toContain("1.2 GiB");
    expect(text).toContain("2.0 GiB");
  });

  it("names the asset that waits for review and forgets it after the decision", async () => {
    const draft = { id: "a-9", slug: "telur", name: "Telur ceplok", category: "prop", tags: [], versions: 1, latest_version: 1, status: "draft", formats: ["glb"], created_at: NOW, updated_at: NOW };
    const waiting = "GET /api/v1/owner/visual-assets?status=draft&limit=5";
    replies[waiting] = { items: [draft], next_cursor: null };
    const { rerender } = render(<VisualAssets route={["visual-assets"]} />);

    expect((await screen.findByRole("link", { name: "Telur ceplok" })).getAttribute("href")).toBe("#/visual-assets/assets/a-9");
    expect(screen.getByRole("link", { name: /Menunggu tinjauan ?2/ }).getAttribute("href")).toBe("#/visual-assets/review");

    // The counts are read again when the owner comes back from another section.
    rerender(<VisualAssets route={["visual-assets", "review"]} />);
    replies[waiting] = { items: [], next_cursor: null };
    replies["GET /api/v1/owner/visual-assets/work/status"] = { ...status, counts: { ...status.counts, draft: 0 } };
    rerender(<VisualAssets route={["visual-assets"]} />);
    expect(await screen.findByRole("link", { name: /Menunggu tinjauan ?0/ })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Telur ceplok" })).toBeNull();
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

  it("offers the licences the server lets an owner state, and the job kinds it runs", async () => {
    replies["GET /api/v1/owner/visual-assets/acquisitions/options"] = {
      limits: {}, bounds: {}, steps: [], style_parameters: {},
      licenses: [
        { id: "CC0-1.0", reusable: true, selectable: true },
        { id: "CC-BY-NC-4.0", reusable: false, selectable: true },
        { id: "LicenseRef-NASA-3D-Public-Domain", reusable: true, selectable: false },
      ],
    };
    const { rerender } = render(<VisualAssets route={["visual-assets", "import"]} />);
    await screen.findByRole("option", { name: "CC0-1.0" });
    const license = screen.getByLabelText("Lisensi") as HTMLSelectElement;
    // Nothing is claimed about the licence until the owner states it.
    expect(license.value).toBe("");
    expect([...license.options].map((option) => option.textContent)).toEqual([
      "Belum diketahui",
      "CC0-1.0",
      "CC-BY-NC-4.0 (tidak bisa dipakai produksi)",
    ]);

    rerender(<VisualAssets route={["visual-assets", "queue"]} />);
    expect(((await screen.findByRole("option", { name: "Akuisisi" })) as HTMLOptionElement).value).toBe("acquire");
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

  it("starts an acquisition with the server's own plan and shows its candidates", async () => {
    const ACQUIRE = "55555555-5555-5555-5555-555555555555";
    const options: Schemas["AcquireOptions"] = {
      limits: {
        max_tokens: 60000,
        max_turns: 12,
        max_documents: 20,
        max_download_bytes: 52428800,
        max_active_seconds: 900,
      },
      bounds: {
        max_tokens: { min: 1000, max: 60000 },
        max_turns: { min: 1, max: 12 },
        max_documents: { min: 1, max: 20 },
        max_download_bytes: { min: 1, max: 52428800 },
        max_active_seconds: { min: 30, max: 900 },
      },
      steps: ["discover_source", "pick_resource", "map_style", "write_metadata", "import_candidate"],
      style_parameters: { layers: { type: "integer", min: 2, max: 8, default: 4 } },
      licenses: [{ id: "CC0-1.0", reusable: true }],
    };
    const acquisition: Schemas["AcquireView"] = {
      id: ACQUIRE,
      status: "succeeded",
      reason: null,
      attempts: 1,
      generation: 1,
      url: "https://example.test/style",
      brief: "torn paper",
      step: "done",
      steps: {},
      budget: { tokens_used: 120, turns: 3 },
      limits: { max_tokens: 60000, max_turns: 12 },
      usage: [],
      discovery: {
        source: { url: "https://example.test/style", kind: "page", sha256: "a".repeat(64) },
        candidates: [{ source_id: "src-1", path: "cover.png", kind: "file", license_id: "CC0-1.0" }],
        licenses: [{ id: "CC0-1.0" }],
        dependencies: [],
        refusals: [],
      },
      provenance: null,
      candidate: { kind: "asset", asset_id: "a-1", version_id: "v-1", license_id: "CC0-1.0" },
      proposal: null,
      error: { code: "pack.unreadable", detail: { message: "Not a model", next_action: "Choose another" } },
      skill: null,
      created_at: NOW,
      started_at: NOW,
      finished_at: NOW,
      allowed_actions: ["retry"],
    };
    replies["GET /api/v1/owner/visual-assets/acquisitions/options"] = options;
    replies["GET /api/v1/owner/visual-assets/acquisitions"] = { items: [acquisition] };
    replies[`GET /api/v1/owner/visual-assets/acquisitions/${ACQUIRE}`] = acquisition;
    replies[`GET /api/v1/owner/visual-assets/acquisitions/${ACQUIRE}/events`] = [];
    replies["POST /api/v1/owner/visual-assets/acquisitions"] = acquisition;
    replies["GET /api/v1/owner/visual-assets/demands?state=open"] = { items: [], total: 0, next_before: null };

    render(<VisualAssets route={["visual-assets", "acquire"]} />);

    const url = (await screen.findByLabelText("URL sumber (HTTPS)")) as HTMLInputElement;
    const brief = screen.getByLabelText("Ringkasan kebutuhan aset") as HTMLTextAreaElement;
    fireEvent.change(url, { target: { value: "https://example.test/style" } });
    fireEvent.change(brief, { target: { value: "torn paper" } });
    fireEvent.click(screen.getByRole("button", { name: "Mulai akuisisi" }));

    await vi.waitFor(() =>
      expect(
        sent.some(
          (call) => call.method === "POST" && call.path === "/api/v1/owner/visual-assets/acquisitions",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText(/cover\.png/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe("pack.unreadable Not a modelChoose another");
    expect(screen.getByText("Buka aset untuk pratinjau dan persetujuan")).toBeTruthy();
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
      total: 51,
    };

    render(<VisualAssets route={["visual-assets", "demands"]} />);

    const link = await screen.findByRole("link", { name: "Timun Mas berlari" });
    expect(link.getAttribute("href")).toBe(`#/visual-assets/demands/${DEMAND}`);
    expect(screen.getByText("Menunggu pencarian di katalog gratis")).toBeTruthy();
    // More demands than one page: the count is visible and the rest is reachable.
    expect(screen.getByText("Menampilkan 1–1 dari 51 permintaan")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Halaman 2" }));
    expect(window.location.hash).toContain("page=2");
    expect(screen.getByRole("link", { name: "Permintaan Aset" }).getAttribute("href")).toBe(
      "#/visual-assets/demands",
    );
  });

  it("edits the details of an asset and sends only what changed", async () => {
    const asset = { id: "a-2", slug: "botol", name: "Botol", category: "prop", description: null, tags: ["kaca", "botol"], formats: [], versions: 0, latest_version: null, version_list: [], created_at: NOW, updated_at: NOW };
    const path = "/api/v1/owner/visual-assets/a-2";
    replies[`GET ${path}`] = asset;
    replies[`PATCH ${path}`] = json({ error: { code: "validation.failed", message: "Nama terlalu panjang" } }, 422);
    render(<VisualAssets route={["visual-assets", "assets", "a-2"]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Edit detail aset" }));
    fireEvent.change(screen.getByLabelText("Nama"), { target: { value: "Botol kaca" } });
    fireEvent.change(screen.getByLabelText(/^Tag/), { target: { value: "kaca, minuman ,," } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan perubahan" }));
    // A refused change keeps the form and what was typed.
    expect((await screen.findByRole("alert")).textContent).toContain("Nama terlalu panjang");
    expect((screen.getByLabelText("Nama") as HTMLInputElement).value).toBe("Botol kaca");

    const saved = { ...asset, name: "Botol kaca", tags: ["kaca", "minuman"] };
    replies[`PATCH ${path}`] = saved;
    replies[`GET ${path}`] = saved;
    fireEvent.click(screen.getByRole("button", { name: "Simpan perubahan" }));
    expect(await screen.findByRole("heading", { name: "Botol kaca" })).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Edit detail aset" })).toBeNull();
    expect(patched.at(-1)).toEqual({ name: "Botol kaca", tags: ["kaca", "minuman"] });
  });

  it("verifies the source of a manual import with a stated reason", async () => {
    const source = { source_url: "https://example.test/bottle", license_id: "CC0-1.0", verification_status: "unverified" };
    const version = { id: "v-1", version: 1, status: "draft", format: "glb", sha256: "a".repeat(64), created_by: "user:x", created_at: NOW, source };
    const asset = { id: "a-1", slug: "bottle", name: "Botol", category: "prop", tags: [], formats: ["glb"], versions: 1, latest_version: 1, version_list: [version], created_at: NOW, updated_at: NOW };
    replies["GET /api/v1/owner/visual-assets/a-1"] = asset;
    replies["GET /api/v1/owner/visual-assets/versions/v-1"] = version;
    replies["POST /api/v1/owner/visual-assets/versions/v-1/verify-source"] = version;
    render(<VisualAssets route={["visual-assets", "assets", "a-1"]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Verifikasi sumber versi 1" }));

    await vi.waitFor(() => expect(sent.some((call) => call.path.endsWith("/verify-source"))).toBe(true));

    // The version list follows a review, without a page reload.
    const approved = { ...version, status: "approved" };
    replies["GET /api/v1/owner/visual-assets/a-1"] = { ...asset, version_list: [approved] };
    replies["GET /api/v1/owner/visual-assets/versions/v-1"] = approved;
    replies["POST /api/v1/owner/visual-assets/versions/v-1/approve"] = approved;
    fireEvent.click(await screen.findByRole("button", { name: "Setujui versi 1" }));
    await vi.waitFor(() => expect(screen.getAllByText("Disetujui", { selector: "li *" })).not.toHaveLength(0));
  });
});

describe("Characters", () => {
  const APPROVED = "55555555-5555-5555-5555-555555555555";
  const OWN = "66666666-6666-6666-6666-666666666666";
  const DRAFT = "77777777-7777-7777-7777-777777777777";
  const model = (version_id: string, name: string, more: Partial<Schemas["HumanoidModel"]> = {}) => ({
    version_id, asset_id: version_id, name, version: 1, sha256: "0".repeat(64), license_id: "MIT",
    clips: { idle: 2, walk: 1 }, missing: ["fall"], slots: ["top" as const], colours: { top: "#336699" }, refusal: null, ...more,
  });
  const people: Schemas["Humanoids"] = {
    characters: [
      {
        character: "man", source: "approved", choice: null, model: model(APPROVED, "Low Poly Man"),
        reason: null, colours: {}, approved_version_id: APPROVED,
      },
    ],
    models: [
      model(APPROVED, "Low Poly Man"),
      model(OWN, "Farmer"),
      model(DRAFT, "Draft person", { refusal: "visual.humanoid_not_approved" }),
    ],
    actions: ["idle", "walk", "fall"],
    slots: ["skin", "hair", "top", "bottom"],
    render_gap: "render_worker_outdated",
  };

  it("replaces a character with another registered model and says what blocks the rest", async () => {
    const PATH = "/api/v1/owner/visual-assets/humanoids";
    replies[`GET ${PATH}`] = people;
    replies[`PUT ${PATH}/man`] = people;
    render(<VisualAssets route={["visual-assets", "characters"]} />);
    const select = await screen.findByLabelText("Model");
    screen.getByText(/belum bisa menggambar karakter/);
    expect(screen.getByRole<HTMLOptionElement>("option", { name: /Draft person/ }).disabled).toBe(true);
    screen.getByText(/Versi ini belum disetujui/);
    // Only the material this model carries can be coloured.
    screen.getByLabelText("Atasan");
    expect(screen.queryByLabelText("Kulit")).toBeNull();
    const save = screen.getByRole<HTMLButtonElement>("button", { name: "Simpan" });
    expect(save.disabled).toBe(true);
    fireEvent.change(select, { target: { value: OWN } });
    fireEvent.click(save);
    await vi.waitFor(() => expect(sent).toContainEqual({ method: "PUT", path: `${PATH}/man` }));
  });

  it("finds science pictures and scene templates by subject and dimension, in the reader's language", async () => {
    const eruption = { id: "a-1", slug: "erupsi", name: "Eruption column", names: { id: "Kolom erupsi", en: "Eruption column" }, category: "geology.volcanology", tags: [], versions: 1, latest_version: 1, status: "approved", formats: ["jpeg"], kind: "photo", dimension: "2d", license_id: "CC-BY-2.0", created_at: NOW, updated_at: NOW };
    const template = (id: string, domain: string, title: string, dimensions: string[]) => ({
      id, domain, title: { id: title, en: id }, purpose: "process", accuracy: "schematic", keywords: [id], projections: [], dimensions, params: {},
    });
    replies["GET /api/v1/owner/visual-assets"] = { items: [eruption], next_cursor: null };
    replies["GET /api/v1/owner/visual-assets/choices"] = {
      domains: ["geology", "physics"],
      kinds: ["photo"],
      templates: [
        template("volcano", "geology", "Penampang gunung api", ["2.5d", "2d"]),
        template("gravity_well", "physics", "Kelengkungan ruang-waktu", ["3d"]),
      ],
    };
    window.location.hash = "#/visual-assets/library?dimension=2.5d";
    const { unmount } = render(<VisualAssets route={["visual-assets", "library"]} />);

    expect(await screen.findByText("Penampang gunung api")).toBeTruthy();
    expect(screen.queryByText("Kelengkungan ruang-waktu")).toBeNull();
    expect(screen.queryByText("Kolom erupsi")).toBeNull();
    unmount();

    window.location.hash = "#/visual-assets/library?domain=geology";
    render(<VisualAssets route={["visual-assets", "library"]} />);
    expect(await screen.findByText("Kolom erupsi")).toBeTruthy();
    expect(screen.getByText("Foto · 2D · JPEG")).toBeTruthy();
    expect(screen.getByText("Lisensi: CC-BY-2.0")).toBeTruthy();
    expect(screen.queryByText("Kelengkungan ruang-waktu")).toBeNull();
  });

  it("changes a limit on its own page and links a refused file to it", async () => {
    const limit = (key: string, environment: string, allowed: string[] | null = null) => ({
      key, group: "Visual: Batas", description: key, hint: "1 to 100", stored: null, environment,
      effective: environment, allowed_values: allowed, kind: "integer", default: null, nullable: true,
      required: false, scope: ["read", "write", "reset"], recovery: null,
    });
    const path = "/api/v1/owner/managed-settings/visual.import.max_file_mb";
    replies["GET /api/v1/owner/managed-settings"] = [
      { ...limit("exec.lease_seconds", "60"), group: "Eksekusi" },
      limit("visual.import.max_file_mb", "100"),
      limit("visual.preview.size", "1080x1920", ["1080x1920", "1920x1080"]),
    ];
    replies[`PUT ${path}`] = new Response(null, { status: 204 });
    const { unmount } = render(<VisualAssets route={["visual-assets", "settings"]} />);

    const field = await screen.findByLabelText("Ukuran berkas terbesar (MB)");
    expect(screen.getByRole("option", { name: "Mendatar (1920×1080)" })).toBeTruthy();
    expect(screen.queryByText("exec.lease_seconds")).toBeNull();
    const save = screen.getByRole<HTMLButtonElement>("button", { name: "Simpan perubahan" });
    expect(save.disabled).toBe(true);
    fireEvent.change(field, { target: { value: "40" } });
    fireEvent.click(save);
    await vi.waitFor(() => expect(patched).toEqual([{ value: "40" }]));
    expect(await screen.findByText("Tersimpan.")).toBeTruthy();
    unmount();

    replies[`GET /api/v1/owner/visual-assets/work/imports/${JOB}`] = {
      id: JOB, client_key: null, status: "failed", total: 1, succeeded: 0, failed: 1, created_at: NOW, updated_at: NOW,
      items: [{
        id: DEMAND, item_key: "gunung", state: "failed", attempts: 1, asset_id: null, version_id: null,
        error_code: "file.too_large", error_detail: { message: "The file is larger than 40 MB", limit_mb: 40 },
      }],
    };
    window.location.hash = `#/visual-assets/import?batch=${JOB}`;
    render(<VisualAssets route={["visual-assets", "import"]} />);
    const link = await screen.findByRole("link", { name: "Ubah batasnya" });
    expect(link.getAttribute("href")).toBe("#/visual-assets/settings");
    expect(link.closest("p")?.textContent).toContain("40 MB");
  });
});
