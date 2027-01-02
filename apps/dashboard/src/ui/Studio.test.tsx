import holdReasons from "../../../../services/api/src/ve_api/studio/hold_reasons.json";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { diffLines } from "./studioDiff";
import { StudioProfiles } from "./views/StudioProfiles";
import { StudioSchedules } from "./views/StudioSchedules";
import { parseLines, toLines } from "./studioLexicon";

const VIDEO = "api-lilin_id_short_std";
const DEVELOP = {
  kind: "develop", format: "short", samples: 101, retried: 3, tokens: 2_150_000, tokens_high: 5_920_000,
  steps: 30, seconds: 870, estimated_idr: 494.4,
};
const PRESET = {
  preset_key: "science-short",
  title: "Science Short",
  brand_id: "sains",
  format: "short",
  defaults: { gate_policy: "assisted" },
  min_seconds: 15,
  max_seconds: 180,
  preselected: true,
  visual_styles: {
    auto: "Otomatis",
    "cartoon-2d": "Kartun 2D (tersedia)",
    "cartoon-2.5d": "Kartun 2.5D (belum tersedia)",
  },
};

const detail = (over: Record<string, unknown> = {}) => ({
  video_id: VIDEO,
  title: "Api lilin",
  family_slug: "api-lilin",
  topic_id: "TOP-API-001",
  preset_key: "science-short",
  language: "id-ID",
  mode: "assisted",
  owner: "studio",
  shadow: false,
  stop_at: "ready",
  auto_private: false,
  editorial_status: "in_review",
  video_revision: 1,
  next_package_seq: 1,
  input: { request_id: "r1", input_type: "brief", input_text: "Kenapa api lilin?", created_at: "2026-12-11T01:00:00Z" },
  gates: [{ gate: "script_review", video_revision: 1, status: "pending", decided_by: null, reason: null }],
  tasks: [],
  documents: [{ path: `videos/${VIDEO}/deliverable.md`, kind: "deliverable", version: 2 }],
  assets: [],
  production: null,
  progress: { step: "script", state: "waiting_owner", phase: null, elapsed_seconds: 7200 },
  cost_usd: 0.42,
  ...over,
});

let replies: Record<string, unknown> = {};
let posts: { path: string; headers: Headers; body: unknown }[] = [];
let urls: string[] = [];

beforeEach(() => {
  posts = [];
  urls = [];
  replies = {
    "GET /api/v1/owner/environment": { environment: "dev", production: false, session_seconds: 28800 },
    "GET /api/v1/owner/preferences": {
      locale: "id",
      default: "en",
      options: ["en", "id"],
      updated_at: null,
    },
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t" },
    "GET /api/v1/owner/summary": { orchestrator_active: true, storage_ready: true },
    "GET /api/v1/owner/studio/held-tasks": { items: [], total: 0, page: 1 },
    "GET /api/v1/owner/studio/in-progress": { items: [] },
    "GET /api/v1/owner/studio/production": { items: [], total: 0, page: 1, page_size: 25, schedules: [], models: [] },
    "GET /api/v1/owner/studio/presets": [PRESET],
    "GET /api/v1/owner/studio/setup": { can_create: true, items: [{ key: "runner", state: "ready" }] },
    "GET /api/v1/owner/studio/production-skills": [],
    "GET /api/v1/owner/production-options": {
      voice_engines: [
        { engine: "libra", model: "Libra-TTS", voices: ["nina", "sofia"], uses_nfe: false },
      ],
      nfe_min: 8,
      nfe_max: 64,
      nfe_default: 32,
      renderers: ["hyperframes"],
      image_strategies: ["ai_first"],
      publishing_platforms: ["youtube"],
      languages: ["id", "en"],
    },
    "POST /api/v1/owner/studio/preflight": { style: "auto", width: 1080, height: 1920, seconds: 60, language: "id", blockers: [], notes: ["Durasi diatur dari ide Anda: 60 detik."] },
    "POST /api/v1/owner/studio/requests": { request_id: "r1", status: "accepted", video_id: null, replayed: false, notes: ["Durasi diatur dari ide Anda: 60 detik."] },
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
  vi.stubGlobal("fetch", async (input: Request | string, init?: RequestInit) => {
    // The API client passes a Request; the raw uploads pass a URL string and the bytes in `init`.
    const raw = typeof input === "string";
    const url = new URL(raw ? input : input.url, "http://localhost");
    const request = {
      url: url.toString(),
      method: raw ? (init?.method ?? "GET") : input.method,
      headers: new Headers(raw ? init?.headers : input.headers),
    };
    const path = url.pathname;
    urls.push(url.toString());
    if (request.method === "POST" || request.method === "PUT") {
      const text = raw ? "" : await (input as Request).clone().text();
      const body = raw ? { raw: request.url } : text ? JSON.parse(text) : null;
      posts.push({ path, headers: request.headers, body });
    }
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

describe("Koreksi gaya dan tujuan", () => {
  it("offers only what the server allows and saves the owner's choice", async () => {
    const base = `/api/v1/owner/studio/videos/${VIDEO}`;
    const path = `${base}/corrections`;
    replies[`GET ${path}`] = {
      editable: true,
      locked_because: null,
      visual_style: "cartoon-2d",
      visual_style_corrected: false,
      visual_styles: [
        { value: "cartoon-2d", label: "Kartun 2D", available: false },
        { value: "cartoon-2.5d", label: "Kartun 2.5D", available: true },
      ],
      target_platforms: [],
      target_platforms_corrected: false,
      target_platforms_options: [
        { destination: "youtube-sains", platform: "youtube", label: "Sains", readiness: "ready" },
        { destination: "tiktok-sains", platform: "tiktok", label: "Sains", readiness: "disabled" },
      ],
    };
    replies[`PUT ${base}/visual-style`] = { video_id: VIDEO };
    window.location.hash = `#/studio/${VIDEO}?tab=produksi`;
    render(<App />);
    const select = (await screen.findByLabelText("Gaya visual")) as HTMLSelectElement;
    expect(select.value).toBe("cartoon-2d");
    expect((screen.getByRole("option", { name: "Kartun 2D" }) as HTMLOptionElement).disabled).toBe(true);
    expect(screen.getByText("(siap)")).toBeTruthy();
    expect(screen.getByText("(dimatikan)")).toBeTruthy();
    fireEvent.change(select, { target: { value: "cartoon-2.5d" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan gaya" }));
    await waitFor(() => expect(posts.map((post) => post.path)).toContain(`${base}/visual-style`));
    expect(posts.find((post) => post.path === `${base}/visual-style`)?.body).toEqual({
      visual_style: "cartoon-2.5d",
    });
  });
});

describe("Buat Video", () => {
  it("says what was never set up, and only that stops the button", async () => {
    const items = [
      { key: "runner", state: "missing" },
      { key: "voice", state: "offline" },
      { key: "render", state: "ready" },
      { key: "chat", state: "missing" },
      { key: "images", state: "unknown" },
    ];
    replies["GET /api/v1/owner/studio/setup"] = { can_create: false, items };
    window.location.hash = "#/studio/baru";
    render(<App />);
    const notice = await screen.findByRole("region", { name: "Yang perlu diatur dulu" });
    expect(within(notice).getByText(/Penulis video/)).toBeTruthy();
    expect(within(notice).getByText(/Pembaca narasi/)).toBeTruthy();
    expect(within(notice).queryByText(/Perender video/)).toBeNull();
    expect(within(notice).getByText("Belum diatur")).toBeTruthy();
    expect(within(notice).getByRole("link", { name: "Atur gambar AI" }).getAttribute("href")).toBe("#/pengaturan/ai");
    expect((screen.getByRole("button", { name: "Buat Video" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("opens on the preset and the length limits the server names", async () => {
    replies["GET /api/v1/owner/studio/costs"] = { usual: [DEVELOP] };
    replies["GET /api/v1/owner/studio/presets"] = [
      { ...PRESET, preset_key: "science-long", title: "Science Long", format: "long", min_seconds: 60, max_seconds: 720, preselected: false },
      PRESET,
    ];
    window.location.hash = "#/studio/baru";
    render(<App />);
    const preset = (await screen.findByLabelText("Format")) as HTMLSelectElement;
    // A first video needs an idea and a format; the rest has a default and stays out of the way.
    const more = screen.getByText("Pengaturan lanjutan").closest("details") as HTMLElement;
    expect(more.contains(preset)).toBe(false);
    for (const name of ["Profil editorial (opsional)", "Mode", "Kategori konten (opsional)", "Skill produksi"])
      expect(within(more).getByLabelText(name)).toBeTruthy();
    expect(preset.value).toBe("science-short");
    const length = screen.getByLabelText("Durasi target (detik)") as HTMLInputElement;
    expect([length.min, length.max]).toEqual(["15", "180"]);
    // What this format usually takes, and nothing for a format the server has not measured.
    expect(await screen.findByText(/2,2 juta token, sekitar Rp494, 14 mnt/)).toBeTruthy();
    fireEvent.change(preset, { target: { value: "science-long" } });
    expect(screen.queryByText(/juta token/)).toBeNull();
    expect([length.min, length.max]).toEqual(["60", "720"]);
    // What the server took from the brief is still readable after the one click that creates it.
    fireEvent.change(screen.getByLabelText("Brief video"), { target: { value: "Durasi 60 detik" } });
    fireEvent.click(screen.getByRole("button", { name: "Buat Video" }));
    expect(await screen.findByText("Permintaan diterima")).toBeTruthy();
    expect(screen.getByText("Durasi diatur dari ide Anda: 60 detik.")).toBeTruthy();
  });

  it("checks a plan on request without creating a Video", async () => {
    window.location.hash = "#/studio/baru";
    render(<App />);
    const box = await screen.findByLabelText("Brief video");
    fireEvent.change(box, { target: { value: "Kenapa langit biru?" } });
    fireEvent.click(screen.getByRole("button", { name: "Periksa rencana" }));
    expect(await screen.findByText("Rencana produksi")).toBeTruthy();
    expect(screen.getByText("Durasi diatur dari ide Anda: 60 detik.")).toBeTruthy();
    expect(posts.filter((post) => post.path.endsWith("/requests"))).toHaveLength(0);
  });


  it("keeps an explicit skill inside the server's compatible styles", async () => {
    replies["GET /api/v1/owner/studio/presets"] = [
      {
        ...PRESET,
        visual_styles: {
          auto: "Otomatis",
          "cartoon-2d": "Kartun 2D (tersedia)",
          "full-3d": "Full 3D (tersedia)",
        },
      },
    ];
    replies["GET /api/v1/owner/studio/production-skills"] = [
      {
        name: "reel-skills-hero-object-doc",
        description: "Full 3D objects",
        available: true,
        digest: null,
        styles: ["full-3d"],
        compatible_styles: ["full-3d"],
        origin: "system",
        version: 1,
      },
    ];
    window.location.hash = "#/studio/baru";
    render(<App />);
    const skill = (await screen.findByLabelText("Skill produksi")) as HTMLSelectElement;
    await waitFor(() => expect(skill.options).toHaveLength(2));
    fireEvent.change(skill, { target: { value: "reel-skills-hero-object-doc" } });
    expect(screen.getByRole("radio", { name: /Full 3D/ })).toBeTruthy();
    expect(screen.queryByRole("radio", { name: /Kartun 2D/ })).toBeNull();
    expect(screen.getByText(/Gaya yang cocok:/)).toBeTruthy();
    cleanup();
    replies["GET /api/v1/owner/studio/profiles"] = [];
    replies["GET /api/v1/owner/studio/schedules"] = { items: [] };
    replies["GET /api/v1/owner/destinations"] = [];
    for (const [View, label] of [[StudioProfiles, "Profil baru"], [StudioSchedules, "Jadwal baru"]] as const) {
      render(<View />);
      fireEvent.click(await screen.findByText(label));
      const picker = await screen.findByLabelText("Skill produksi");
      await screen.findByText("reel-skills-hero-object-doc");
      fireEvent.change(picker, { target: { value: "reel-skills-hero-object-doc" } });
      const styles = await screen.findByLabelText("Gaya visual");
      expect(styles.querySelector('option[value="cartoon-2d"]:disabled')).toBeTruthy();
      expect(styles.querySelector('option[value="full-3d"]:enabled')).toBeTruthy();
      cleanup();
    }
  });

  it("changes the label and help text with the input type", async () => {
    window.location.hash = "#/studio/baru";
    render(<App />);
    expect(await screen.findByLabelText("Brief video")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Buat Video" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Jenis masukan"), { target: { value: "raw_script" } });
    expect(screen.getByLabelText("Naskah mentah")).toBeTruthy();
    expect(screen.getByText(/Tempel naskah yang sudah ada/)).toBeTruthy();
  });

  it("creates the Video on the first click and sends one Idempotency-Key", async () => {
    window.location.hash = "#/studio/baru";
    render(<App />);
    const box = await screen.findByLabelText("Brief video");
    expect(screen.getByText(/Penerbitan tetap menunggu keputusan Anda/)).toBeTruthy();
    fireEvent.change(box, { target: { value: "Kenapa langit biru?" } });
    const submit = screen.getByRole("button", { name: "Buat Video" });
    fireEvent.click(submit);
    fireEvent.click(submit);
    await waitFor(() => expect(screen.getByText("Permintaan diterima")).toBeTruthy());
    const sent = posts.filter((p) => p.path === "/api/v1/owner/studio/requests");
    expect(sent).toHaveLength(1);
    expect(sent[0].headers.get("idempotency-key")).toMatch(/^ui-/);
    expect(sent[0].body).toMatchObject({
      input_type: "brief",
      preset_key: "science-short",
      mode: "automatic",
    });
  });

});

describe("Detail Video", () => {
  it("keeps an imported draft read-only", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ owner: "git", editorial_status: "draft", gates: [] });
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText(/Video arsip dari katalog Git lama/)).toBeTruthy();
    expect(screen.queryByText("Hentikan Video ini")).toBeNull();
    expect(screen.queryByText("Simpan format")).toBeNull();
    expect(posts).toEqual([]);
  });

  it("shows the script gate only while it waits, and approving posts the decision", async () => {
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    const steps = await screen.findByRole("list", { name: "Tahap pembuatan video" });
    expect(steps.querySelector('[aria-current="step"]')?.textContent).toMatch(/Naskah.*Menunggu Anda · 2/);
    fireEvent.click(await screen.findByRole("button", { name: "Setujui naskah" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/gates/script_review"))?.body).toEqual({ decision: "approve", notes: null }),
    );
  });

  it("asks for a reason before rejecting the script", async () => {
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Tolak naskah" }));
    const reason = screen.getByLabelText("Alasan untuk tolak naskah");
    expect(reason).toHaveProperty("required", true);
    fireEvent.change(reason, { target: { value: " Salah arah " } });
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi tolak" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/gates/script_review"))?.body).toEqual({
        decision: "reject", notes: "Salah arah",
      }),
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

describe("Otonomi", () => {
  const autoGate = [{ gate: "script_review", video_revision: 1, status: "auto", decided_by: "studio-policy", reason: null }];

  it("lets the owner ask for changes after the script passed by itself, and says where the Video stops", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      mode: "automatic",
      editorial_status: "approved_for_handoff",
      gates: autoGate,
    });
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/gates/script_review`] = {
      video_id: VIDEO,
      editorial_status: "revision_required",
    };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText(/Siap terbit: naskah dan paket berjalan sendiri/)).toBeTruthy();
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      mode: "automatic", editorial_status: "approved_for_handoff", gates: autoGate,
      production: { packages: [{ status: "accepted" }] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Muat ulang status" }));
    expect(await screen.findByText(/Paket diterima Video Engines/)).toBeTruthy();
    expect(posts).toEqual([]);
    expect(screen.queryByRole("button", { name: "Setujui naskah" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Minta perubahan naskah" }));
    fireEvent.change(screen.getByLabelText("Apa yang perlu diubah?"), { target: { value: "Persingkat." } });
    fireEvent.click(screen.getByRole("button", { name: "Kirim catatan revisi" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/gates/script_review"))?.body).toEqual({
        decision: "request_changes",
        notes: "Persingkat.",
      }),
    );
  });

  it("says every scheduled Video waits for the owner, even one recorded as publish", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      mode: "automatic",
      stop_at: "publish",
      auto_private: true,
      editorial_status: "approved_for_handoff",
      gates: autoGate,
      production: { packages: [{ status: "awaiting_approval", stages: { render: "done", qc: "passed" } }] },
    });
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(
      await screen.findByText(/Siap terbit: Video lolos QC dan menunggu keputusan publikasi Anda/),
    ).toBeTruthy();
    expect(screen.getByText(/naskah dan paket berjalan sendiri, Anda yang menerbitkan/)).toBeTruthy();
  });
});

describe("Jadwal Studio", () => {
  const daily = {
    schedule_key: "daily",
    cron: "35 3,9,15,21 * * *",
    preset_key: "science-short",
    mode: "automatic",
    shadow: true,
    active: true,
    next_fire_at: "2026-12-12T08:35:00Z",
    last_fired_at: null,
    stop_at: null,
  };

  it("says why schedules start nothing while a needed part was never installed", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [];
    replies["GET /api/v1/owner/credentials"] = [];
    replies["GET /api/v1/owner/destinations"] = [];
    replies["GET /api/v1/owner/studio/schedules"] = { items: [daily] };
    replies["GET /api/v1/owner/studio/setup"] = { can_create: false, items: [{ key: "render", state: "missing" }] };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);
    const notice = await screen.findByRole("region", { name: "Yang perlu diatur dulu" });
    expect(within(notice).getByText(/jadwal otomatis berhenti/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Jalankan sekarang" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("turns a schedule real only after the owner confirms what it will do", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [];
    replies["GET /api/v1/owner/credentials"] = [];
    replies["GET /api/v1/owner/destinations"] = [];
    replies["GET /api/v1/owner/studio/schedules"] = { items: [daily] };
    replies["POST /api/v1/owner/studio/schedules/daily/activate"] = { ...daily, shadow: false, stop_at: "ready" };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);
    expect(await screen.findByText(/Shadow: video dari jadwal ini hanya untuk perbandingan/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Nyalakan jadwal sungguhan" }));
    expect(posts.some((p) => p.path.endsWith("/activate"))).toBe(false);
    expect(
      screen.getByText(/berjalan sampai siap terbit, dan menunggu persetujuan Anda\. Lanjutkan\?/),
    ).toBeTruthy();
    replies["GET /api/v1/owner/studio/schedules"] = { items: [{ ...daily, shadow: false, stop_at: "ready" }] };
    fireEvent.click(screen.getByRole("button", { name: "Nyalakan" }));
    await waitFor(() => expect(posts.some((p) => p.path === "/api/v1/owner/studio/schedules/daily/activate")).toBe(true));
    fireEvent.click(await screen.findByRole("button", { name: "Kembalikan ke shadow" }));
    await waitFor(() => expect(posts.some((p) => p.path === "/api/v1/owner/studio/schedules/daily/shadow")).toBe(true));
  });
});

describe("Langkah berikutnya", () => {
  it("explains a shadow Video and promotes it instead of offering a failing approval", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ shadow: true });
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/promote`] = { video_id: VIDEO, editorial_status: "in_review" };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText(/hanya untuk perbandingan dengan scheduler lama/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Setujui naskah" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Jadikan video nyata" }));
    await waitFor(() => expect(posts.some((p) => p.path.endsWith("/promote"))).toBe(true));
  });

  it("says who the Video waits for while a task runs", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      editorial_status: "approved",
      gates: [],
      tasks: [
        {
          task_id: "t1", kind: "package", status: "claimed", attempts: 1, max_attempts: 3, hold_reason: null,
          created_at: "2026-12-11T01:00:00Z", updated_at: "2026-12-11T01:00:00Z",
        },
      ],
    });
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText(/sedang dikerjakan penulis video/)).toBeTruthy();
    expect(screen.getByText("Penulis video")).toBeTruthy();
  });

  it("tells a finished package check apart from an accepted package", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      editorial_status: "on_hold",
      gates: [],
      tasks: [
        {
          task_id: "t9", kind: "package", status: "succeeded", attempts: 1, max_attempts: 3, hold_reason: null, allowed_actions: [],
          created_at: "2026-12-11T01:00:00Z", updated_at: "2026-12-11T01:00:00Z",
        },
      ],
    });
    window.location.hash = `#/studio/${VIDEO}?tab=task`;
    render(<App />);
    expect(await screen.findByText(/Pemeriksaan paket selesai, tetapi paket belum diterima/)).toBeTruthy();
  });

  it("opens the Terbit tab from the address and shows this Video's outputs only", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ editorial_status: "approved_for_handoff", gates: [] });
    replies["GET /api/v1/owner/reviews"] = { items: [], next: null };
    window.location.hash = `#/studio/${VIDEO}?tab=terbit`;
    render(<App />);
    expect(await screen.findByText(/Belum ada hasil render untuk Video ini/)).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Terbitkan" }).getAttribute("aria-selected")).toBe("true");
    expect(urls.some((u) => u.includes("/owner/reviews?") && u.includes(`video_id=${VIDEO}`))).toBe(true);
    cleanup();
    // Once it is out, nothing on the tab asks for a decision.
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      editorial_status: "approved_for_handoff",
      gates: [],
      production: { packages: [{ status: "done", stages: { publication: "published" } }] },
    });
    render(<App />);
    expect(await screen.findByText(/Video sudah terbit/)).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Terbitkan" })).toBeTruthy();
  });

  it("names the voice and renderer on the Produksi tab and says the picture model is not recorded", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/production-info`] = {
      workflow_key: "production-render",
      tts: { engine: "libra", model: "Libra-TTS", voice: "nina", nfe: null, source: "workflow" },
      renderer: { name: "remotion", source: "bundle", reason: "clips" },
      renderer_alternatives: ["remotion", "hyperframes"],
      image_models: ["gpt-image-1"],
      voice_setting: "incomplete",
    };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Produksi" }));
    expect(await screen.findByText("libra · Libra-TTS · nina")).toBeTruthy();
    expect(screen.getByText("remotion")).toBeTruthy();
    expect(screen.getByText(/diminta paket; belum dirender/)).toBeTruthy();
    expect(screen.getByText(/Remotion karena klip/)).toBeTruthy();
    expect(screen.getByText(/Alternatif tersedia/)).toBeTruthy();
    expect(screen.getByText("gpt-image-1")).toBeTruthy();
    expect(screen.getByText(/belum lengkap/)).toBeTruthy();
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


describe("Scene", () => {
  const picture = (id: string, path: string, over: Record<string, unknown> = {}) => ({
    id, path, sha256: "a".repeat(64), size_bytes: 2048, media_type: "image/png", locked: false,
    stale_upstream: false, candidate_of: null, provenance: { source: "scene_visual" },
    created_at: "2026-12-11T02:00:00Z", ...over,
  });
  const scenesReply = (owner = "studio") => ({
    video_id: VIDEO,
    owner,
    scenes: [
      {
        scene_id: "S1", position: 0, narration: "Api lilin bulat.", visual_brief: "Nyala lilin bulat",
        strategy: "still_image", task_open: false,
        current: [picture("11111111-1111-1111-1111-111111111111", `videos/${VIDEO}/assets/hook.svg`, { stale_upstream: true, locked: true })],
        candidates: [picture("22222222-2222-2222-2222-222222222222", `videos/${VIDEO}/assets/candidates/S1/a.png`, { candidate_of: "11111111-1111-1111-1111-111111111111" })],
      },
    ],
  });
  const open = async () => {
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Scene" }));
  };

  it("shows pictures with text alternatives and says in words that one is locked and stale", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/scenes`] = scenesReply();
    await open();
    expect(await screen.findByAltText(/Gambar yang dipakai untuk scene S1: hook.svg/)).toBeTruthy();
    expect(screen.getByAltText(/Pilihan gambar untuk scene S1: a.png/)).toBeTruthy();
    expect(screen.getByText("Terkunci")).toBeTruthy();
    expect(screen.getByText("Brief berubah sejak dikunci")).toBeTruthy();
  });

  it("asks once before choosing an option, then posts the choice", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/scenes`] = scenesReply();
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/scenes/S1/choose`] = { video_id: VIDEO, editorial_status: "approved", repackage: true };
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Pilih" }));
    expect(posts.filter((p) => p.path.endsWith("/choose"))).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Ya, ganti" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/choose"))?.body).toEqual({ asset_id: "22222222-2222-2222-2222-222222222222" }),
    );
  });

  it("locks and unlocks the picture in use", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/scenes`] = scenesReply();
    replies["POST /api/v1/owner/studio/assets/11111111-1111-1111-1111-111111111111/lock"] = { video_id: VIDEO };
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Buka kunci" }));
    await waitFor(() => expect(posts.find((p) => p.path.endsWith("/lock"))?.body).toEqual({ locked: false }));
  });

  it("does not offer changes for a Video that lives in Git", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/scenes`] = scenesReply("git");
    await open();
    expect(await screen.findByText(/diedit di Git/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Pilih" })).toBeNull();
    expect(screen.queryByLabelText(/Unggah gambar/)).toBeNull();
  });
});


describe("Penolakan Video menunggu", () => {
  it("rejects each selected waiting Video after confirmation", async () => {
    const second = "api-lilin-2_id_short_std";
    const row = (video_id: string, title: string) => ({
      video_id, title, preset_key: "science-short", language: "id-ID", mode: "assisted",
      editorial_status: "approved_for_handoff", active_task: null, gate_pending: null,
      updated_at: "2026-12-11T01:00:00Z",
      progress: { step: "publish", state: "waiting_owner", phase: null, elapsed_seconds: 60 },
    });
    replies["GET /api/v1/owner/studio/videos"] = { items: [row(VIDEO, "Api lilin"), row(second, "Api kedua")], total: 2, page: 1 };
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/abandon`] = { video_id: VIDEO, editorial_status: "rejected" };
    replies[`POST /api/v1/owner/studio/videos/${second}/abandon`] = { video_id: second, editorial_status: "rejected" };
    window.location.hash = "#/studio";
    render(<App />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Pilih Api lilin" }));
    fireEvent.click(screen.getByRole("button", { name: "Pilih semua yang menunggu" }));
    fireEvent.click(screen.getByRole("button", { name: "Tolak 2 Video terpilih" }));
    fireEvent.click(screen.getByRole("button", { name: "Tolak" }));
    await waitFor(() => expect(posts.filter((post) => post.path.endsWith("/abandon"))).toHaveLength(2));
    expect(posts.filter((post) => post.path.endsWith("/abandon")).map((post) => post.path)).toEqual([
      `/api/v1/owner/studio/videos/${VIDEO}/abandon`,
      `/api/v1/owner/studio/videos/${second}/abandon`,
    ]);
  });
});

describe("Task hold tanpa Video", () => {
  it("retries and cancels tasks from the Studio list and refreshes the held tasks", async () => {
    const taskId = "a1b2c3d4-0000-4000-8000-000000000001";
    const cancelledId = "a1b2c3d4-0000-4000-8000-000000000002";
    const path = "/api/v1/owner/studio/held-tasks";
    const retryPath = `/api/v1/owner/studio/tasks/${taskId}/retry`;
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    const task = {
      task_id: taskId, kind: "discover", video_id: null, request_id: null,
      hold_reason: "Provider unavailable", hold_help: { code: "opencode.provider", ...holdReasons["opencode.provider"] }, attempts: 2, max_attempts: 2,
      created_at: "2026-12-11T01:00:00Z",
    };
    const cancelPath = `/api/v1/owner/studio/tasks/${cancelledId}/cancel`;
    replies[`GET ${path}`] = {
      items: [task, { ...task, task_id: cancelledId, hold_reason: "Cancelled by owner" }],
      total: 2, page: 1,
    };
    replies[`POST ${retryPath}`] = { task_id: taskId, status: "queued" };
    replies[`POST ${cancelPath}`] = { task_id: cancelledId, status: "cancelled" };
    replies["GET /api/v1/owner/studio/in-progress"] = {
      items: [{ video_id: null, request_id: "r1", task_id: "w1", title: "Kenapa langit biru?", progress: { step: "script", state: "queued", phase: null, elapsed_seconds: 60 } }],
      runner: { last_seen_at: null, silent: true },
    };
    window.location.hash = "#/studio";
    render(<App />);

    // A request no runner has taken is listed with a warning and can be cancelled.
    expect(await screen.findByText(/Penulis video belum pernah mengambil pekerjaan/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Batalkan Kenapa langit biru?" })).toBeTruthy();
    // The Video tab says how many tasks are held; their table is one tab away.
    expect(screen.queryByText("Provider unavailable")).toBeNull();
    expect(await screen.findByText(/2 task tertahan sebelum menjadi Video/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Tertahan 2" }));
    expect(await screen.findByRole("heading", { name: "Task hold tanpa Video" })).toBeTruthy();
    expect(window.location.hash).toBe("#/studio?tab=tertahan");
    expect(await screen.findByText("Provider unavailable")).toBeTruthy();
    expect(screen.getAllByText(new RegExp(holdReasons["opencode.provider"].action)).length).toBe(2);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "cancelled" } });
    expect(screen.queryByText("Provider unavailable")).toBeNull();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    expect(urls.some((url) => new URL(url).pathname === path && new URL(url).searchParams.get("without_video") === "true")).toBe(true);
    const cancelLabel = `Batalkan Riset topik (${cancelledId})`;
    const cancelTask = await screen.findByRole("button", { name: cancelLabel });
    replies[`GET ${path}`] = { items: [task], total: 1, page: 1 };
    fireEvent.click(cancelTask);
    // Cancelling asks for a reason first, and the audit keeps it with the change (F02).
    fireEvent.change(screen.getByLabelText(/Alasan untuk batalkan/), { target: { value: "Duplikat" } });
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi batalkan" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: cancelLabel })).toBeNull());
    expect(posts.find((post) => post.path === cancelPath)?.body).toEqual({ reason: "Duplikat" });
    fireEvent.click(await screen.findByRole("button", { name: `Coba lagi Riset topik (${taskId})` }));
    fireEvent.change(screen.getByLabelText(/Alasan untuk coba lagi/), { target: { value: "Provider recovered" } });
    replies[`GET ${path}`] = { items: [], total: 0, page: 1 };
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi coba lagi" }));
    expect(await screen.findByText("Tidak ada task hold tanpa Video.")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Tertahan 0" })).toBeTruthy();
    expect(posts.find((post) => post.path === retryPath)?.body).toEqual({ reason: "Provider recovered" });
  });
});

describe("Biaya", () => {
  const costs = (today: number, limit: number | null) => ({
    today_usd: today,
    days: [{ day: "2026-12-11", usd: today }],
    presets: [{ preset_key: "science-short", usd: today }],
    limits: {
      daily_usd: limit, preset_daily_usd: null, video_usd: null,
      daily_tokens_million: null, video_tokens_million: 12,
    },
    today_tokens: 3_400_000,
    usual: [DEVELOP],
    reached: [] as { scope: string; spent: number; limit: number; unit: string }[],
  });

  it("shows today's spend against the limit and warns in words when it is reached", async () => {
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    replies["GET /api/v1/owner/studio/costs"] = costs(5, 5);
    window.location.hash = "#/studio?tab=biaya";
    render(<App />);
    expect(await screen.findByText(/dari batas \$5.00/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/Batas tercapai/);
    expect(screen.getByText("science-short")).toBeTruthy();
    const usual = screen.getByRole("table", { name: "Pemakaian yang biasa per task" });
    expect(within(usual).getByText("Menulis naskah")).toBeTruthy();
    expect(within(usual).getByText("2,2 juta token")).toBeTruthy();
    expect(within(usual).getByText("3 dari 101")).toBeTruthy();
  });

  it("says there is no limit when none is set, and shows a Video's tokens and cost", async () => {
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    const unpriced = { day: new Date().toISOString().slice(0, 10), usd: 0, estimated_idr: 2047 };
    replies["GET /api/v1/owner/studio/costs"] = { ...costs(0, null), days: [unpriced] };
    window.location.hash = "#/studio?tab=biaya";
    render(<App />);
    expect(await screen.findAllByText(/tanpa batas harian/)).toHaveLength(2); // dollars and tokens
    // A provider that reports no price does not make the day free.
    expect(screen.getByText(/dilaporkan penyedia, perkiraan Rp2\.047 dari token/)).toBeTruthy();
    expect(screen.getByRole("cell", { name: "perkiraan Rp2.047" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    replies[`GET /api/v1/owner/studio/production/${VIDEO}`] = {
      video: {
        spend: { actual_usd: null, estimated_usd: null, estimated_idr: 873.74, unknown_attempts: 1 },
        tokens: { input_tokens: 3727093, output_tokens: 71782, unknown_attempts: 0 },
      },
    };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText("3.727.093 masuk, 71.782 keluar")).toBeTruthy();
    // A provider that reports no price gets an estimate from the tokens, never $0.
    expect(screen.getByText("Perkiraan Rp874")).toBeTruthy();
    expect(screen.getByText("1 percobaan tanpa biaya tercatat")).toBeTruthy();
    expect(screen.queryByText("$0.42")).toBeNull();
  });

  it("names the Video a token limit holds and links to the limit", async () => {
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    replies["GET /api/v1/owner/studio/costs"] = {
      ...costs(0, null),
      reached: [{ scope: `video:${VIDEO}`, spent: 12_600_000, limit: 12_000_000, unit: "tokens" }],
    };
    window.location.hash = "#/studio?tab=biaya";
    render(<App />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(`${VIDEO}: 12,6 juta token dari batas 12 juta token`);
    expect(screen.getByRole("link", { name: "Ubah batas di Pengaturan" }).getAttribute("href")).toBe("#/pengaturan/ai");
    cleanup();
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({
      editorial_status: "revision_required",
      gates: [],
      tasks: [
        {
          task_id: "t1", kind: "revise", status: "queued", attempts: 0, max_attempts: 3, hold_reason: null, over_limit: true,
          allowed_actions: [], created_at: "2026-12-11T01:00:00Z", updated_at: "2026-12-11T01:00:00Z",
        },
      ],
    });
    window.location.hash = `#/studio/${VIDEO}?tab=task`;
    render(<App />);
    expect(await screen.findByText(/^Menunggu karena batas biaya atau token AI tercapai/)).toBeTruthy();
    expect(screen.getByText(/menunggu karena batas biaya atau token AI tercapai\. Buka tab Task/)).toBeTruthy();
  });

  it("shows unknown production values as unknown and opens the detail", async () => {
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    replies["GET /api/v1/owner/studio/costs"] = costs(0, null);
    const row = {
      video_id: VIDEO,
      title: "Api lilin",
      preset_key: "science-short",
      video_revision: 1,
      editorial_status: "approved",
      schedule_key: null,
      started_at: "2026-12-11T01:00:00Z",
      completed_at: null,
      production_seconds: null,
      workflow_state: null,
      attempts: 2,
      retries: 1,
      recoveries: 1,
      spend: { actual_usd: null, estimated_usd: null, estimated_idr: null, unknown_attempts: 2 },
      tokens: { input_tokens: null, output_tokens: null, unknown_attempts: 2 },
      models: [],
    };
    replies["GET /api/v1/owner/studio/production"] = { items: [row], total: 1, page: 1, page_size: 25, schedules: [], models: [] };
    const mp4 = { artifact_type: "media.video", media_type: "video/mp4", video_revision: 1, size_bytes: 2048 };
    replies[`GET /api/v1/owner/studio/production/${VIDEO}`] = {
      video: row, stages: [], attempts: [], recovery: [],
      outputs: [
        { ...mp4, artifact_id: "33333333-3333-3333-3333-333333333333", state: "PROMOTED" },
        { ...mp4, artifact_id: "44444444-4444-4444-4444-444444444444", state: "INVALID" },
        { ...mp4, artifact_id: "55555555-5555-5555-5555-555555555555", state: "PROMOTED", media_type: "video/webm" },
      ],
    };
    window.location.hash = "#/studio?tab=produksi";
    render(<App />);
    expect(await screen.findByText("2 percobaan tanpa biaya tercatat")).toBeTruthy();
    expect(screen.queryByText("Aktual $0.00")).toBeNull();
    // The newest production comes first until the account chooses another order.
    expect(screen.getByRole("columnheader", { name: "Mulai" }).getAttribute("aria-sort")).toBe("descending");
    fireEvent.click(screen.getByRole("button", { name: "Video" }));
    await waitFor(() =>
      expect(urls.some((url) => url.includes("/studio/production?") && url.includes("sort=title") && url.includes("order=asc"))).toBe(true),
    );
    expect(await screen.findByText("2 percobaan tanpa biaya tercatat")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: `Rincian ${VIDEO}` }));
    expect(await screen.findByText("Tidak ada kejadian pemulihan.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Unduh MP4" }).getAttribute("download")).toBe("Api-lilin-33333333.mp4");
  });
});


describe("Bahasa", () => {
  it("offers only languages the Family lacks, once the Video is approved, and posts the choice", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ editorial_status: "approved", gates: [] });
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/languages`] = {
      videos: [{ video_id: VIDEO, language: "id-ID", editorial_status: "approved", translating: false }],
    };
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/languages`] = { video_id: VIDEO, task_id: "t1" };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    const select = (await screen.findByLabelText("Tambah bahasa")) as HTMLSelectElement;
    await waitFor(() => {
      const values = [...select.options].map((o) => o.value);
      expect(values).not.toContain("id");
      expect(values).toContain("en");
    });
    fireEvent.change(select, { target: { value: "en" } });
    fireEvent.click(screen.getByRole("button", { name: "Terjemahkan" }));
    await waitFor(() =>
      expect(posts.find((p) => p.path.endsWith("/languages"))?.body).toEqual({ language: "en" }),
    );
  });

  it("says why there is no form while the Video is not approved", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/languages`] = { videos: [] };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    expect(await screen.findByText(/setelah Video disetujui/)).toBeTruthy();
    expect(screen.queryByLabelText("Tambah bahasa")).toBeNull();
  });
});


describe("Suara", () => {
  it("reads and writes the lexicon as one line per word", () => {
    expect(parseLines("NASA = na-sa\nKerak bumi == kerak buumi\n\n")).toEqual({
      entries: [
        { from: "NASA", to: "na-sa", case: false },
        { from: "Kerak bumi", to: "kerak buumi", case: true },
      ],
    });
    expect(parseLines("tanpa tanda sama").error).toMatch(/Baris 1/);
    expect(toLines(parseLines("a = b\nC == d").entries)).toBe("a = b\nC == d");
  });

  it("shows the voice profile and saves an edited lexicon", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ voice: { engine: "libra", model: "Libra-TTS", voice: "nina" } });
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 1, entries: [{ from: "NASA", to: "na-sa", case: false }] };
    replies[`PUT /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 2, repackage: false };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Suara" }));
    expect(await screen.findByText("nina")).toBeTruthy();
    const box = (await screen.findByLabelText(/Satu kata per baris/)) as HTMLTextAreaElement;
    expect(box.value).toBe("NASA = na-sa");
    fireEvent.change(box, { target: { value: "NASA = na-sa\nLED = el-i-di" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan kamus" }));
    await waitFor(() => expect(posts.some((p) => p.path.endsWith("/lexicon"))).toBe(true));
    expect(posts.find((p) => p.path.endsWith("/lexicon"))?.body).toEqual({ entries: [{ from: "NASA", to: "na-sa", case: false }, { from: "LED", to: "el-i-di", case: false }] });
  });
});


describe("Dengarkan suara", () => {
  it("starts a preview, waits for the voice, then offers the audio", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}`] = detail({ voice: { engine: "libra", model: "Libra-TTS", voice: "nina" } });
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 0, entries: [] };
    replies[`POST /api/v1/owner/studio/videos/${VIDEO}/voice-preview`] = { instance_id: "i1" };
    replies["GET /api/v1/owner/studio/voice-previews/i1"] = { state: "SUCCEEDED", task_state: "SUCCEEDED", ready: true, reason: null };
    window.location.hash = `#/studio/${VIDEO}`;
    const { container } = render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Suara" }));
    fireEvent.click(await screen.findByRole("button", { name: "Dengarkan" }));
    await waitFor(() => expect(posts.find((p) => p.path.endsWith("/voice-preview"))?.body).toEqual({ text: "Halo, ini contoh suara untuk Video ini." }));
    await waitFor(() => expect(container.querySelector("audio")?.getAttribute("src")).toBe("/api/v1/owner/studio/voice-previews/i1/audio"), { timeout: 4000 });
  });

  it("shows no player when the preset has no voice profile", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 0, entries: [] };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Suara" }));
    expect(await screen.findByText(/belum menetapkan profil suara/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Dengarkan" })).toBeNull();
  });
});


describe("Musik latar", () => {
  it("needs a file and a license, then sends the track with its license in the query", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 0, entries: [] };
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/music`] = { version: 0, music: null };
    replies[`PUT /api/v1/owner/studio/videos/${VIDEO}/music`] = { version: 1, repackage: false };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Suara" }));
    expect(await screen.findByText(/Belum ada musik/)).toBeTruthy();
    const save = screen.getByRole("button", { name: "Simpan musik" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    const file = new File([new Uint8Array([73, 68, 51])], "tema.mp3", { type: "audio/mpeg" });
    fireEvent.change(screen.getByLabelText("Berkas musik"), { target: { files: [file] } });
    expect(save.disabled).toBe(true); // a file alone is not enough: the license is required
    fireEvent.change(screen.getByLabelText(/Lisensi \(wajib\)/), { target: { value: "CC0-1.0" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => {
      const sent = posts.find((p) => p.path.endsWith("/music"));
      expect(sent).toBeTruthy();
      const url = new URL((sent?.body as { raw: string }).raw);
      expect(url.searchParams.get("name")).toBe("tema.mp3");
      expect(url.searchParams.get("license_id")).toBe("CC0-1.0");
      expect(url.searchParams.get("gain_db")).toBe("-20");
      expect(sent?.headers.get("X-CSRF-Token")).not.toBeNull();
    });
  });

  it("shows the track and its license, and offers to remove it", async () => {
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/lexicon`] = { version: 0, entries: [] };
    replies[`GET /api/v1/owner/studio/videos/${VIDEO}/music`] = {
      version: 2,
      music: { file: "tema.mp3", license: { id: "CC-BY-4.0" }, gain_db: -18, duck: true, sha256: "0" },
    };
    window.location.hash = `#/studio/${VIDEO}`;
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: "Suara" }));
    expect(await screen.findByText("CC-BY-4.0")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hapus musik" })).toBeTruthy();
  });
});

describe("Kalender konten", () => {
  const day = (offset: number) =>
    new Date(Date.UTC(2027, 0, 4, 3, 0, 0) + offset * 86_400_000).toISOString();

  const calendar = (over: Record<string, unknown> = {}) => ({
    generated_at: day(0),
    horizon: { from_time: day(-30), to_time: day(7), upcoming_days: 7, history_days: 30 },
    schedules: [
      {
        schedule_key: "daily",
        display_name: "Setiap pagi",
        cron: "0 3 * * *",
        timezone: "Asia/Jakarta",
        mode: "assisted",
        shadow: false,
        active: true,
        archived_at: null,
        profile_key: "science-shorts",
        production_skill: null,
        category: "sains",
        language: "id",
        format: "short",
        planned_topic: "Gunung Ijen",
        next_fire_at: day(1),
      },
    ],
    upcoming: [
      {
        schedule_key: "daily",
        slot: "2027-01-05T03:00",
        fires_at: day(1),
        timezone: "Asia/Jakarta",
        planned_topic: "Gunung Ijen",
        conflict: null,
      },
      {
        schedule_key: "daily",
        slot: "2027-01-06T03:00",
        fires_at: day(2),
        timezone: "Asia/Jakarta",
        planned_topic: null,
        conflict: { kind: "duplicate_topic", detail: "gunung ijen!" },
      },
    ],
    manual_actuals: [
      {
        request_id: "manual-request-id",
        created_at: day(0),
        schedule_key: null,
        profile_key: null,
        request_language: "id",
        language: "en",
        format: "short",
        video_format: "short",
        category: null,
        status: "accepted",
        video_id: null,
        title: "Request only title",
        editorial_status: null,
        video_revision: null,
      },
    ],
    publications: [],
    fired: [
      {
        schedule_key: "daily",
        slot: "2027-01-04T03:00",
        fires_at: day(0),
        timezone: "Asia/Jakarta",
        kind: "fired",
        task_status: "succeeded",
        hold_reason: null,
        reason_code: null,
        request_id: "r1",
        video_id: "api-lilin_id_short_std",
        title: "Kenapa api lilin bulat",
        editorial_status: "in_review",
        language: "id",
        format: "short",
        profile_key: "science-shorts",
        category: "sains",
        video_revision: 2,
        conflict: null,
      },
    ],
    ...over,
  });

  it("reads ahead from the cron and back from what already ran", async () => {
    replies["GET /api/v1/owner/studio/calendar"] = calendar();
    window.location.hash = "#/kalender?date=2027-01-04T03%3A00%3A00.000Z";
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Kalender konten" })).toBeTruthy();
    // The schedule goes by the name its owner gave it, not by its key.
    expect((await screen.findAllByText("Setiap pagi")).length).toBeGreaterThan(0);
    expect(screen.queryByText("daily")).toBeNull();
    expect(screen.getAllByText("Kenapa api lilin bulat").length).toBeGreaterThan(0);
    // The fired occurrence points at the Video it reached, with its editorial status.
    expect(screen.getByRole("link", { name: "api-lilin_id_short_std" }).getAttribute("href")).toBe(
      "#/studio/api-lilin_id_short_std",
    );
    expect(screen.queryByText("dijalankan manual")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(screen.getByRole("option", { name: "Direview" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "id" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "short" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "science-shorts" })).toBeTruthy();
    expect(screen.getByText("Revisi 2")).toBeTruthy();
    expect(screen.queryByRole("option", { name: "published" })).toBeNull();

    // The whole period in one list: a fixed topic is shown, a discovery slot stays undecided.
    fireEvent.click(screen.getByRole("tab", { name: /^Kalender/ }));
    expect((await screen.findAllByText("Gunung Ijen")).length).toBeGreaterThan(0);
    expect(screen.getByText("belum ditentukan")).toBeTruthy();
  });

  it("searches, orders and pages a long tab, and says when the server cut it", async () => {
    const one = calendar().fired[0];
    replies["GET /api/v1/owner/studio/calendar"] = calendar({
      occurrence_limit: 200,
      truncated: ["fired"],
      fired: Array.from({ length: 30 }, (_, n) => ({ ...one, slot: `slot-${n}`, title: `Kejadian ${n}` })),
    });
    window.location.hash = "#/kalender?date=2027-01-04T03%3A00%3A00.000Z";
    render(<App />);
    const table = () => screen.getByRole("table", { name: "Sudah berjalan" });
    await screen.findByRole("table", { name: "Sudah berjalan" });
    expect(within(table()).getAllByRole("row")).toHaveLength(26);
    expect(screen.getByText(/dipotong di 200 baris/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Halaman berikutnya" }));
    expect(within(table()).getAllByRole("row")).toHaveLength(6);

    // A new order starts at the first page again, ordered as numbers rather than text.
    fireEvent.click(within(table()).getByRole("button", { name: "Topik" }));
    expect(within(table()).getAllByRole("row")[1].textContent).toContain("Kejadian 0");
    expect(within(table()).getAllByRole("row")[3].textContent).toContain("Kejadian 2");

    fireEvent.change(screen.getByRole("searchbox", { name: "Cari di Sudah berjalan" }), { target: { value: "kejadian 29" } });
    expect(within(table()).getAllByRole("row")).toHaveLength(2);

    fireEvent.click(screen.getByRole("tab", { name: /^Permintaan manual/ }));
    expect(await screen.findByText("Request only title")).toBeTruthy();
    expect(screen.queryByText(/dipotong di/)).toBeNull();
  });

  it("asks the API for the window the owner picks", async () => {
    replies["GET /api/v1/owner/studio/calendar"] = calendar();
    window.location.hash = "#/kalender?days=30&back=90";
    render(<App />);

    await screen.findByRole("heading", { name: "Kalender konten" });
    await waitFor(() =>
      expect(
        urls.some((url) => url.includes("/owner/studio/calendar")),
      ).toBe(true),
    );
  });

  it("shows a manual schedule run without presenting it as a normal occurrence", async () => {
    const manual = calendar().fired[0];
    replies["GET /api/v1/owner/studio/calendar"] = calendar({
      upcoming: [],
      fired: [{ ...manual, slot: "manual-3f2a", kind: "manual" }],
    });
    window.location.hash = "#/kalender?date=2027-01-04T03%3A00%3A00.000Z";
    localStorage.setItem("ve.language", "id");
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Kalender konten" })).toBeTruthy();
    expect(await screen.findByText("dijalankan manual")).toBeTruthy();
    expect(screen.queryByText("permintaan dibuat, Video belum ada")).toBeNull();
  });
});
