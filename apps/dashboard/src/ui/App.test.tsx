import holdReasons from "../../../../services/api/src/ve_api/studio/hold_reasons.json";
import axe from "axe-core";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../api/client";
import { Button } from "@/components/ui/button";
import { App } from "./App";
import { age, aspect, initials, recent, size, wib } from "./format";
import { pageTitle } from "./headings";
import { parseHash, useHashQuery } from "./hooks";
import { ErrorBoundary } from "./parts";
import { isLight, readTheme, THEME_KEY, type Theme } from "./theme";
import themeScript from "../../public/theme.js?raw";

const NOW = "2026-12-02T10:00:00Z";
const JOB = "22222222-2222-2222-2222-222222222222";
const task: Schemas["Task"] = {
  id: "11111111-1111-1111-1111-111111111111",
  workflow_instance_id: JOB,
  workflow_key: "production",
  node_id: "transcode",
  task_type: "media.transcode",
  task_class: "ffmpeg",
  state: "HOLD",
  state_reason_code: "retry.exhausted",
  state_changed_at: "2026-12-02T09:59:00Z",
  phase: null,
  progress_percent: null,
  progress_updated_at: null,
  last_heartbeat_at: null,
  depends_on: [],
  actions: ["retry", "cancel"],
};
const job: Schemas["InstanceSummary"] = {
  id: JOB,
  workflow_key: "production",
  workflow_name: "Vertikal",
  title: "Judul contoh",
  updated_at: NOW,
  width: 1080,
  height: 1920,
  awaiting_review: false,
  superseded: false,
  current_task: {
    id: task.id,
    node_id: "render",
    task_type: "media.transcode",
    state: "RUNNING",
    state_reason_code: null,
    phase: "transcode",
    progress_percent: null,
  },
  state: "RUNNING",
  state_reason_code: null,
  priority: 50,
  created_at: NOW,
  completed_at: null,
  package_id: "PH-DEMO-001",
  package_revision: "1.0",
  task_counts: { RUNNING: 1 },
};
const review: Schemas["Review"] = {
  artifact: {
    id: "33333333-3333-3333-3333-333333333333",
    artifact_type: "media.video",
    media_type: "video/mp4",
    state: "PROMOTED",
    size_bytes: 2048,
    sha256: "a".repeat(64),
    created_at: NOW,
    produced_by_task_id: task.id,
  },
  workflow_instance_id: JOB,
  workflow_key: "production",
  package_id: "PH-DEMO-001",
  package_revision: "1.0",
  brand_id: "science",
  publish_metadata: {},
  has_thumbnail: false,
  credits: [],
  title: "Judul contoh",
  width: 1080,
  height: 1920,
  duration_seconds: 120,
  qc_passed: true,
  qc: [],
  decisions: [],
  publications: [],
};
// No planned targets: the owner picks the destination, as for a handoff without a package.
const manualPlan: Schemas["PublicationPlan"] = {
  artifact_id: review.artifact.id,
  sha256: "a".repeat(64),
  mode: "manual",
  brand_id: null,
  targets: [],
  approve: [],
  description: "",
  missing_channels: [],
  protected: true,
};
const emptyFooter: Schemas["Footer"] = {
  version: null,
  text: "",
  links: [],
  channels: [],
  missing: [],
  preview: "",
  limits: { text_chars: 1000, links: 12, label_chars: 80, url_chars: 300, description_bytes: 5000 },
};
const summary: Schemas["Summary"] = {
  active_productions: 4,
  awaiting_review: 2,
  held_tasks: 1,
  workers_online: 3,
  workers_total: 4,
  storage_ready: true,
  orchestrator_active: true,
  orchestrator_last_pass: NOW,
  server_time: NOW,
};

type Sent = { method: string; path: string; body: unknown; csrf: string | null };
let sent: Sent[] = [];
let replies: Record<string, unknown> = {};
let urls: string[] = [];

const productionOptions: Schemas["ProductionOptions"] = {
  voice_engines: [
    { engine: "libra", model: "Libra-TTS", voices: ["nina", "sofia"], uses_nfe: false },
  ],
  nfe_min: 8,
  nfe_max: 64,
  nfe_default: 32,
  renderers: ["hyperframes", "remotion"],
  image_strategies: ["ai_first", "stock_first"],
  publishing_platforms: ["youtube"],
  account_platforms: ["instagram"],
  caption_max_chars: 2200,
  thumb_offset_min_ms: 0,
  thumb_offset_max_ms: 600000,
  languages: ["id", "en"],
};

const rendererOptions = {
  renderers: [
    { name: "hyperframes", available: true, features: ["2d", "compose@1"], templates: [] },
    { name: "remotion", available: true, features: ["2d", "clips"], templates: ["compose@1"] },
  ],
  auto: true,
};

const knownDestination = (id: string, brand: string, readiness = "ready"): Schemas["DestinationOut"] => ({
  id,
  platform: "youtube",
  brand_id: brand,
  serves_every_brand: false,
  label: id,
  enabled: true,
  auto_private: false,
  readiness: readiness as Schemas["DestinationOut"]["readiness"],
  credential_updated_at: readiness === "ready" ? NOW : null,
  defaults: {},
  account_id: null,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  sent = [];
  urls = [];
  replies = {
    "GET /api/v1/owner/environment": {
      environment: "dev",
      production: false,
      session_seconds: 28800,
      auth_mode: "oidc",
      auth_methods: ["oidc"],
      password_enabled: false,
      oidc_enabled: true,
    },
    "GET /api/v1/owner/session": {
      subject: "sub",
      display_name: "Operator",
      csrf_token: "t-1",
      role: "owner",
      method: "oidc",
      login: null,
    },
    "GET /api/v1/owner/summary": summary,
    "GET /api/v1/owner/studio/in-progress": { items: [] },
    "GET /api/v1/owner/studio/setup": { can_create: true, items: [] },
    "GET /api/v1/owner/studio/readiness": { days: 30, target_percent: 90, videos: 4, ready: 3, ready_without_help: 2, published: 1 },
    "GET /api/v1/owner/studio/held-tasks": { items: [], total: 0, page: 1 },
    "GET /api/v1/owner/instances": { items: [job], next: null },
    "GET /api/v1/owner/tasks": { items: [task], next: null, server_time: NOW },
    "GET /api/v1/owner/reviews": { items: [], next: null },
    "GET /api/v1/owner/inventory": { items: [{}], total: 1, page: 1, page_size: 1 },
    "GET /api/v1/owner/workers": { items: [], server_time: NOW },
    "GET /api/v1/owner/audit": { items: [], next: null },
    "GET /api/v1/owner/destinations": [],
    "GET /api/v1/owner/publishing-accounts": [],
    "GET /api/v1/owner/vault": { available: true },
    "GET /api/v1/owner/credentials": [],
    "GET /api/v1/owner/managed-settings": [],
    "GET /api/v1/owner/protection": {
      enabled: true,
      logo: null,
      opacity: 0.5,
      width_percent: 20,
      portrait: { left: 0.05, top: 0.05, width_scale: 1 },
      landscape: { left: 0.05, top: 0.05, width_scale: 0.75 },
      limits: { logo_max_bytes: 1572864, logo_max_pixels: 2048, logo_min_pixels: 128 },
    },
    "GET /api/v1/owner/telegram": { telegram_user_ids: [] },
    "GET /api/v1/owner/workflows": [],
    "GET /api/v1/owner/production-options": productionOptions,
    "GET /api/v1/owner/publication-plan": manualPlan,
    "GET /api/v1/owner/publishing-footer": emptyFooter,
    "GET /api/v1/owner/image-routes": { primary: { base_url: "", model: "", key_present: false }, fallback: { base_url: "", model: "", key_present: false }, url_limit: 200, key_limit: 8000, model_pattern: "^.+$" },
    "GET /api/v1/owner/chat-routes": { routes: [], legacy: null, max_routes: 3, url_limit: 200, key_limit: 8000, model_pattern: "^.+$" },
    "GET /api/v1/owner/model3d-vision-route": {
      mode: "inherit",
      dedicated: null,
      effective: null,
      status: "missing",
      error_code: "vision.unconfigured",
      url_limit: 200,
      model_pattern: "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$",
      key_limit: 3724,
    },
    "GET /api/v1/owner/studio/renderers": rendererOptions,
    "GET /api/v1/owner/studio/schedules": { items: [] },
    "GET /api/v1/owner/studio/presets": [],
    "GET /api/v1/owner/studio/production-skills": [],
    "GET /api/v1/owner/studio/profiles": [],
    "GET /api/v1/owner/studio/editorial-clients": [],
    "GET /api/v1/owner/studio/submissions": [],
    "GET /api/v1/owner/views": { views: {}, page_sizes: [25, 50, 100] },
    "GET /api/v1/owner/shell": { theme: null, sidebar: null, hidden_menu: [], hideable: ["jobs", "audit"] },
    "PATCH /api/v1/owner/shell": { theme: null, sidebar: null, hidden_menu: [], hideable: ["jobs", "audit"] },
    "GET /api/v1/owner/preferences": {
      locale: "id",
      default: "id",
      options: ["en", "id"],
      updated_at: null,
    },
  };
  detail([]);
  vi.stubGlobal("fetch", async (request: Request | string, init?: RequestInit) => {
    // The typed client sends Request objects; the Zernio helper sends a relative URL string.
    const call = typeof request === "string" ? new Request(new URL(request, "https://ui.test"), init) : request;
    const path = new URL(call.url).pathname;
    urls.push(call.url);
    const text = await call.text();
    sent.push({
      method: call.method,
      path,
      body: text ? JSON.parse(text) : null,
      csrf: call.headers.get("x-csrf-token"),
    });
    const reply = replies[`${call.method} ${path}`];
    if (reply === undefined) {
      return json({ error: { code: "auth.unauthorized", message: "Sign in" } }, 401);
    }
    return reply instanceof Response ? reply.clone() : json(reply);
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  document.documentElement.classList.remove("light");
  window.location.hash = "";
});

const writes = () => sent.filter((call) => call.method !== "GET");
const button = (name: string) => screen.getByRole("button", { name });
/** Presses the confirming button of the open confirmation dialog. */
const confirmDialog = (name: string) =>
  fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name }));
const checkConfirmed = () =>
  fireEvent.click(screen.getByLabelText(/Saya sudah memeriksa video final/));

function detail(tasks: Schemas["Task"][]) {
  replies[`GET /api/v1/owner/instances/${JOB}`] = {
    instance: job,
    version_number: 1,
    tasks,
    can_cancel: true,
    server_time: NOW,
  };
}

describe("dashboard", () => {
  it("creates the first account from the link the server printed, and says how to get one", async () => {
    replies = {
      "GET /api/v1/owner/environment": {
        environment: "prod",
        production: true,
        session_seconds: 28800,
        auth_mode: "unconfigured",
        auth_methods: [],
        password_enabled: false,
        oidc_enabled: false,
      },
      "GET /api/v1/owner/session": json({ error: { code: "auth.not_configured", message: "no" } }, 503),
      "POST /api/v1/setup/owner": json({ error: { code: "auth.setup_link_invalid", message: "no" } }, 403),
    };
    const bare = render(<App />);
    expect(await screen.findByText(/make setup-link/)).toBeTruthy();
    bare.unmount();

    window.location.hash = "#/mulai?token=abc";
    render(<App />);
    const phrase = "four plain words here";
    const type = async (label: string, value: string) =>
      fireEvent.change(await screen.findByLabelText(label), { target: { value } });
    await type("Your name", "Mahesa");
    await type("Username", "mahesa");
    await type("Passphrase", phrase);
    await type("Repeat the passphrase", "four plain");
    const create = screen.getByRole("button", { name: "Create the account and sign in" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    await type("Repeat the passphrase", phrase);
    fireEvent.click(create);
    expect(await screen.findByText(/older than an hour/)).toBeTruthy();
    expect(sent.at(-1)?.body).toEqual({
      token: "abc",
      login: "mahesa",
      display_name: "Mahesa",
      password: phrase,
    });
  });

  it("asks for a sign-in when there is no session", async () => {
    sessionStorage.setItem("ve.returnTo", "https://example.org/untrusted");
    replies = {
      "GET /api/v1/owner/environment": {
        environment: "dev",
        production: false,
        session_seconds: 28800,
        auth_mode: "oidc",
        auth_methods: ["oidc"],
        password_enabled: false,
        oidc_enabled: true,
      },
    };
    render(<App />);

    // A signed-out browser has no account choice yet, so it gets the deployment default (English).
    const link = await screen.findByRole("link", { name: "Sign in with single sign-on (SSO)" });
    expect(link.getAttribute("href")).toBe("/api/v1/owner/login");
    expect(screen.queryByText("https://example.org/untrusted")).toBeNull();
    sessionStorage.removeItem("ve.returnTo");
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("shows the counts, the control plane health, and the active job", async () => {
    detail([{ ...task, state: "RUNNING", node_id: "render" }]);
    replies["GET /api/v1/owner/studio/in-progress"] = {
      items: [
        {
          video_id: null,
          request_id: "r1",
          title: "Kenapa langit biru?",
          progress: { step: "script", state: "working", phase: null, elapsed_seconds: 185 },
        },
      ],
    };
    replies["GET /api/v1/owner/studio/held-tasks"] = {
      items: [{ task_id: "s1", kind: "develop", video_id: null, request_id: "r2", hold_reason: "runner.error", hold_help: { code: null, ...holdReasons["*"] }, attempts: 1, max_attempts: 1, created_at: NOW }],
      total: 2,
      page: 1,
    };
    render(<App />);

    const numbers = await screen.findByRole("list", { name: "Ringkasan angka" });
    // Held Studio tasks count as work that needs the owner, and each one links to Studio.
    await waitFor(() => expect(within(numbers).getByText(String(summary.held_tasks + 2))).toBeTruthy());
    expect((await screen.findByRole("link", { name: "Studio: Menulis naskah" })).getAttribute("href")).toBe("#/studio?tab=tertahan");
    await waitFor(() => expect(within(numbers).getByText("3/4")).toBeTruthy());
    expect(screen.getByText("Sistem sehat")).toBeTruthy();
    // How often a Video gets ready without help, against the target, in words and not only colour.
    const readiness = await screen.findByRole("region", { name: "Siap terbit tanpa campur tangan" });
    expect(await within(readiness).findByText("50%")).toBeTruthy();
    expect(within(readiness).getByText("2 dari 4 video. Target 90%.")).toBeTruthy();
    // A request without a Video yet is listed with its step and how long it has been running.
    expect(await screen.findByText("Kenapa langit biru?")).toBeTruthy();
    expect(screen.getByText(/^Dikerjakan · 3/)).toBeTruthy();
    expect(await screen.findByText("9:16")).toBeTruthy();
    // A running task without a trustworthy percentage shows its phase and no bar.
    expect(screen.getByText("transcode")).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("says the control plane is unwell when the orchestrator is silent", async () => {
    replies["GET /api/v1/owner/summary"] = { ...summary, orchestrator_active: false };
    render(<App />);

    expect(await screen.findByText("Sistem bermasalah")).toBeTruthy();
    expect(screen.getByText("Orchestrator diam")).toBeTruthy();
  });

  it("explains a HOLD and retries only after a reason, with the CSRF token", async () => {
    replies[`POST /api/v1/owner/tasks/${task.id}/retry`] = { state: "READY" };
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Ulangi task Transcode" }));
    expect(screen.getByText("Percobaan ulang habis")).toBeTruthy();
    expect(screen.getByText("retry.exhausted")).toBeTruthy();
    expect(writes()).toEqual([]);
    const reason = screen.getByLabelText("Alasan untuk ulangi task Transcode") as HTMLInputElement;
    // Already says what will happen; still editable, still required.
    expect(reason.value).toBe("Antrekan lagi task Transcode. Penyebab sebelumnya: Percobaan ulang habis.");
    expect(reason.required).toBe(true);
    fireEvent.change(reason, { target: { value: "disk dikosongkan" } });
    fireEvent.click(button("Konfirmasi ulangi"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { reason: "disk dikosongkan" }, csrf: "t-1" });
  });

  it("sorts every job from a column header", async () => {
    replies["PUT /api/v1/owner/views/jobs"] = { order: "asc" };
    window.location.hash = "#/jobs";
    render(<App />);
    const table = await screen.findByRole("table", { name: "Daftar job" });

    fireEvent.click(within(table).getByRole("button", { name: "Judul Job" }));

    await waitFor(() => expect(urls.some((url) => url.includes("sort=title&order=asc"))).toBe(true));
  });

  it("shows why a task is blocked and offers only cancel", async () => {
    detail([
      {
        ...task,
        state: "READY",
        state_reason_code: "scheduling.no_eligible_worker",
        actions: ["cancel"],
      },
    ]);
    window.location.hash = `#/jobs/${JOB}`;
    render(<App />);

    expect(await screen.findByText("Tidak ada worker yang memenuhi syarat")).toBeTruthy();
    expect(screen.getByText("scheduling.no_eligible_worker")).toBeTruthy();
    expect(button("Batalkan task Transcode")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ulangi task Transcode" })).toBeNull();
  });

  it("names the current destination blocking a cancelled task without offering restart", async () => {
    detail([{
      ...task,
      state: "CANCELLED",
      state_reason_code: "cancel.owner",
      destination_blocker: {
        code: "destination.unresolved",
        detail: { platform: "instagram", brand_id: "science" },
      },
      actions: [],
    }]);
    window.location.hash = `#/jobs/${JOB}`;
    render(<App />);
    expect(await screen.findByText(/Platform instagram. Brand science. Minta administrator/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ulangi task Transcode" })).toBeNull();
    expect(writes()).toEqual([]);
  });

  it("shows the code when the API refuses an action", async () => {
    replies[`POST /api/v1/owner/tasks/${task.id}/cancel`] = json(
      { error: { code: "task.already_finished", message: "The task already finished" } },
      409,
    );
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Batalkan task Transcode" }));
    fireEvent.click(button("Konfirmasi batalkan"));

    expect((await screen.findByRole("alert")).textContent).toContain("task.already_finished");
  });

  it("keeps publication locked until approved", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    detail([]);
    render(<App />);

    expect(await screen.findByText("Publikasi terkunci sampai disetujui")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Tinjau QC" }).getAttribute("href")).toBe(
      `#/qc/${review.artifact.id}`,
    );
  });

  it("sends a Studio Video's output to its Terbit tab, not to the QC menu", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [{ ...review, studio_video_id: "api-lilin_id_short_std" }], next: null };
    detail([]);
    render(<App />);

    expect((await screen.findByRole("link", { name: "Tinjau QC" })).getAttribute("href")).toBe(
      "#/studio/api-lilin_id_short_std?tab=terbit",
    );
  });

  it("hides the QC menu while no Git Video has an output, and asks only for Git ones", async () => {
    render(<App />);
    const menu = await screen.findByRole("navigation", { name: "Menu utama" });
    await waitFor(() => expect(within(menu).queryByRole("link", { name: "QC & Persetujuan" })).toBeNull());
    expect(urls.some((u) => u.includes("/owner/reviews?") && u.includes("studio=false"))).toBe(true);
    cleanup();

    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    render(<App />);
    const again = await screen.findByRole("navigation", { name: "Menu utama" });
    expect(await within(again).findByRole("link", { name: "QC & Persetujuan" })).toBeTruthy();
  });

  it("hides the Inventaris menu while nothing was handed in from outside or the Git catalogue", async () => {
    const link = (m: HTMLElement) => within(m).queryByRole("link", { name: "Inventaris", hidden: true });
    render(<App />);
    const menu = await screen.findByRole("navigation", { name: "Menu utama" });
    await waitFor(() => expect(link(menu)).toBeTruthy());
    cleanup();

    replies["GET /api/v1/owner/inventory"] = { items: [], total: 0, page: 1, page_size: 1 };
    render(<App />);
    const again = await screen.findByRole("navigation", { name: "Menu utama" });
    await waitFor(() => expect(link(again)).toBeNull());
  });

  it("moves an old QC link of a Studio Video to that Video's Terbit tab", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [{ ...review, studio_video_id: "api-lilin_id_short_std" }], next: null };
    window.location.hash = `#/qc/${review.artifact.id}`;
    render(<App />);

    await waitFor(() => expect(window.location.hash).toBe("#/studio/api-lilin_id_short_std?tab=terbit"));
  });

  it("always shows a phase, a percentage only when reported, and the heartbeat apart", async () => {
    const running = {
      ...task,
      state: "RUNNING",
      phase: "decode",
      last_heartbeat_at: "2026-12-02T09:59:48Z",
      actions: ["cancel" as const],
    };
    detail([running, { ...running, id: "4".repeat(36), node_id: "qc", progress_percent: 42 }]);
    window.location.hash = `#/jobs/${JOB}`;
    render(<App />);

    expect(await screen.findByText("42%")).toBeTruthy();
    expect(screen.getAllByText("decode")).toHaveLength(2);
    expect(screen.getAllByText("12 dtk lalu")).toHaveLength(2);
    expect(screen.getAllByRole("progressbar")).toHaveLength(1);
  });

  it("closes approval when quality control failed, and reports a warning as such", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          qc_passed: false,
          qc: [
            {
              id: 1,
              checker: "media",
              checker_version: "1",
              report_artifact_id: "7".repeat(36),
              created_at: NOW,
              verdict: "FAIL",
              findings: [
                { rule: "media.decodes", passed: false, severity: "critical" },
                { rule: "media.loudness", passed: false, severity: "warning" },
              ],
            },
          ],
        },
      ],
      next: null,
    };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });

    expect(button("Setujui Judul contoh")).toHaveProperty("disabled", true);
    expect(button("Tolak Judul contoh")).toHaveProperty("disabled", false);
    expect(button("Serahkan Judul contoh ke publikasi")).toHaveProperty("disabled", true);
    expect(screen.getByText("Gagal")).toBeTruthy();
    expect(screen.getByText("Peringatan")).toBeTruthy();
  });

  it("hands off only an approved destination", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          decisions: [
            {
              id: 1,
              destination: "youtube",
              decision: "APPROVED",
              qc_override: false,
              decided_by: "owner",
              reason: null,
              created_at: NOW,
            },
          ],
        },
      ],
      next: null,
    };
    replies["POST /api/v1/owner/publications"] = {
      publication_id: "5".repeat(36),
      approval_id: 1,
      created: true,
    };
    replies["GET /api/v1/owner/destinations"] = [
      knownDestination("youtube", "science"),
      knownDestination("tiktok", "science"),
    ];
    window.location.hash = "#/qc";
    render(<App />);
    await screen.findByRole("option", { name: "tiktok (YouTube)" });
    const destination = await screen.findByLabelText("Tujuan publikasi");

    fireEvent.change(destination, { target: { value: "tiktok" } });
    expect(button("Serahkan Judul contoh ke publikasi")).toHaveProperty("disabled", true);
    fireEvent.change(destination, { target: { value: "youtube" } });
    checkConfirmed();
    fireEvent.click(button("Serahkan Judul contoh ke publikasi"));
    confirmDialog("Serahkan");

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      path: "/api/v1/owner/publications",
      body: { artifact_id: review.artifact.id, destination: "youtube" },
    });
  });

  it("approves and hands off in one confirmed action", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    replies["POST /api/v1/owner/approvals"] = { id: 2, created: true };
    replies["POST /api/v1/owner/publications"] = {
      publication_id: "5".repeat(36),
      approval_id: 2,
      created: true,
    };
    window.location.hash = "#/qc";
    render(<App />);
    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });

    checkConfirmed();
    fireEvent.click(button("Setujui & serahkan Judul contoh"));
    confirmDialog("Setujui & serahkan");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      path: "/api/v1/owner/publications",
      body: { artifact_id: review.artifact.id, destination: "youtube", approve: true },
    });
  });
});

describe("destinations in a review", () => {
  it("offers only ready destinations of the package brand", async () => {
    const borrowed = { scene_ids: ["S3", "S4"], total: 6, look_first: true };
    replies["GET /api/v1/owner/reviews"] = { items: [{ ...review, borrowed_pictures: borrowed }], next: null };
    replies["GET /api/v1/owner/destinations"] = [
      knownDestination("youtube-science", "science"),
      knownDestination("youtube-general", "storytelling"),
      { ...knownDestination("youtube-any", "all"), serves_every_brand: true },
      { ...knownDestination("instagram-any", "all"), platform: "instagram", serves_every_brand: true },
      knownDestination("tiktok-science", "science", "credential_missing"),
    ];
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByRole("option", { name: "youtube-science (YouTube)" })).toBeTruthy();
    // The channel for every brand is offered only where the brand has none of its own.
    expect(screen.getByRole("option", { name: /^instagram-any/ })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "youtube-any (YouTube)" })).toBeNull();
    expect(screen.queryByRole("option", { name: "youtube-general (YouTube)" })).toBeNull();
    expect(screen.queryByRole("option", { name: "tiktok-science (YouTube)" })).toBeNull();
    expect(screen.getByText(/Brand paket: science/)).toBeTruthy();
    expect(screen.getByText("Perlu dilihat sebelum terbit")).toBeTruthy();
    expect(screen.getByText(/2 dari 6 adegan memakai gambar adegan terdekat.*S3, S4/)).toBeTruthy();
  });

  it("says so when the package names no brand and offers nothing", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [{ ...review, brand_id: null }], next: null };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube-science", "science")];
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByText(/tidak menyebut brand/)).toBeTruthy();
    expect(screen.queryByRole("option", { name: "youtube-science (YouTube)" })).toBeNull();
  });
});

describe("destination defaults and the handoff form", () => {
  const settings = {
    intake_workflow_key: null,
    storage_provider: "filesystem",
    max_artifact_bytes: 1000,
    session_seconds: 28800,
    heartbeat_interval_seconds: 10,
    lease_seconds: 60,
    max_executions: 3,
    timeouts_seconds: {},
  };

  it("saves the defaults of a destination, and a blank field is sent as removed", async () => {
    replies["GET /api/v1/owner/settings"] = settings;
    replies["GET /api/v1/owner/destinations"] = [
      { ...knownDestination("youtube-science", "science"), defaults: { license: "standard" } },
    ];
    replies["PATCH /api/v1/owner/destinations/youtube-science"] = knownDestination(
      "youtube-science",
      "science",
    );
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Kelola youtube-science" }));
    fireEvent.change(screen.getByLabelText("Boleh di-embed"), { target: { value: "ya" } });
    fireEvent.change(screen.getByLabelText("Dibuat untuk anak"), { target: { value: "tidak" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan default youtube-science" }));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "PATCH",
      path: "/api/v1/owner/destinations/youtube-science",
      body: {
        defaults: {
          license: "standard",
          embeddable: true,
          public_stats_viewable: null,
          contains_synthetic_media: null,
          made_for_kids: false,
        },
      },
      csrf: "t-1",
    });
  });

  it("hands off with only what the owner edited, and the schedule as UTC", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          publish_metadata: { description: "From editorial", license: "standard" },
          has_thumbnail: true,
          decisions: [
            {
              id: 1,
              destination: "youtube",
              decision: "APPROVED",
              qc_override: false,
              decided_by: "owner",
              reason: null,
              created_at: NOW,
            },
          ],
        },
      ],
      next: null,
    };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    replies["POST /api/v1/owner/publications"] = {
      publication_id: "5".repeat(36),
      approval_id: 1,
      created: true,
    };
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });
    fireEvent.click(screen.getByText("Metadata untuk platform dan jadwal tayang"));
    expect(screen.getByText(/ada di kiriman ke produksi\./)).toBeTruthy();
    expect(screen.getByText("Dari editorial: standard")).toBeTruthy();
    expect(screen.getByLabelText("Deskripsi").getAttribute("placeholder")).toBe("From editorial");
    expect(screen.getByText(/\br1\.0\b/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Tag (pisahkan dengan koma)"), {
      target: { value: "fraktal, matematika, fraktal" },
    });
    fireEvent.change(screen.getByLabelText("Boleh di-embed"), { target: { value: "tidak" } });
    fireEvent.change(screen.getByLabelText("Jadwal tayang (zona waktu browser ini)"), {
      target: { value: "2030-01-15T19:30" },
    });
    checkConfirmed();
    fireEvent.click(button("Serahkan Judul contoh ke publikasi"));
    confirmDialog("Serahkan");

    await waitFor(() => expect(writes()).toHaveLength(1));
    const body = writes()[0].body as { overrides: unknown; publish_at: string };
    expect(body.overrides).toEqual({ tags: ["fraktal", "matematika"], embeddable: false });
    expect(body.publish_at).toBe(new Date("2030-01-15T19:30").toISOString());
  });

  it("lists the footage credits of a review, and says when they cannot be read", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          credits: [
            {
              provider: "pexels",
              author: "Ada Lovelace",
              license: "Pexels License",
              source_url: "https://www.pexels.com/photo/1/",
            },
          ],
        },
        {
          ...review,
          artifact: { ...review.artifact, id: "9".repeat(36) },
          credits_error: "credits.bundle_unreadable",
        },
      ],
      next: null,
    };
    window.location.hash = "#/qc";
    render(<App />);

    // A queue lists its outputs first, then opens one at a time (F07).
    const links = await screen.findAllByRole("link", { name: "Judul contoh" });
    expect(links).toHaveLength(2);
    fireEvent.click(links[0]);
    expect(await screen.findByText("Ada Lovelace")).toBeTruthy();
    expect(screen.getByText("Pexels License")).toBeTruthy();
    const download = screen.getByRole("link", { name: "Unduh MP4" });
    expect(download.getAttribute("href")).toBe(`/api/v1/owner/artifacts/${review.artifact.id}/content`);
    expect(download.getAttribute("download")).toBe("Judul-contoh-33333333.mp4");
    fireEvent.click(button("Kembali ke daftar"));
    act(() => {
      window.location.hash = `#/qc?hasil=${"9".repeat(36)}`;
    });
    expect(await screen.findByText("credits.bundle_unreadable")).toBeTruthy();
  });

  it("sends no plan when the owner changed nothing", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          decisions: [
            {
              id: 1,
              destination: "youtube",
              decision: "APPROVED",
              qc_override: false,
              decided_by: "owner",
              reason: null,
              created_at: NOW,
            },
          ],
        },
      ],
      next: null,
    };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    replies["POST /api/v1/owner/publications"] = {
      publication_id: "5".repeat(36),
      approval_id: 1,
      created: true,
    };
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });
    checkConfirmed();
    fireEvent.click(button("Serahkan Judul contoh ke publikasi"));
    confirmDialog("Serahkan");

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({
      artifact_id: review.artifact.id,
      destination: "youtube",
      approve: false,
      overrides: null,
      publish_at: null,
    });
  });
});

describe("uploads", () => {
  const publication = {
    id: "6".repeat(36),
    destination: "youtube-science",
    approval_id: 1,
    created_by: "owner",
    created_at: NOW,
  };

  it("shows how far an upload got, and retries a failed one with a reason", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          publications: [
            { ...publication, upload_state: "FAILED", error_code: "publish.upload_interrupted" },
          ],
        },
      ],
      next: null,
    };
    replies[`POST /api/v1/owner/publications/${publication.id}/retry`] = new Response(null, {
      status: 204,
    });
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByText(/Upload terputus; periksa kanal/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ulangi upload youtube-science" }));
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi upload youtube-science (opsional)"), {
      target: { value: "channel checked, no copy" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi ulangi upload" }));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: `/api/v1/owner/publications/${publication.id}/retry`,
      body: { reason: "channel checked, no copy" },
      csrf: "t-1",
    });
  });

  it("records what the channel shows for an uncertain upload, with the video ID when found", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          publications: [
            { ...publication, upload_state: "UNCERTAIN", error_code: "publish.upload_interrupted" },
          ],
        },
      ],
      next: null,
    };
    replies[`POST /api/v1/owner/publications/${publication.id}/resolve`] = new Response(null, {
      status: 204,
    });
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByText("Belum pasti")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ulangi upload youtube-science" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sudah ada di kanal youtube-science" }));
    fireEvent.change(screen.getByLabelText("ID video di youtube-science"), {
      target: { value: "yt-9" },
    });
    fireEvent.change(screen.getByLabelText("Alasan untuk sudah ada di kanal youtube-science (opsional)"), {
      target: { value: "found it, private" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi sudah ada di kanal" }));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: `/api/v1/owner/publications/${publication.id}/resolve`,
      body: { reason: "found it, private", uploaded: true, remote_id: "yt-9" },
    });
  });

  it("retries a failed thumbnail of an uploaded video with a reason", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          publications: [
            {
              ...publication,
              upload_state: "PUBLISHED",
              thumbnail_state: "FAILED",
              thumbnail_error: "publish.thumbnail_forbidden",
            },
          ],
        },
      ],
      next: null,
    };
    replies[`POST /api/v1/owner/publications/${publication.id}/thumbnail/retry`] = new Response(
      null,
      { status: 204 },
    );
    window.location.hash = "#/qc";
    render(<App />);

    fireEvent.click(
      await screen.findByRole("button", { name: "Ulangi thumbnail youtube-science" }),
    );
    expect(screen.queryByRole("button", { name: "Ulangi upload youtube-science" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi thumbnail youtube-science (opsional)"), {
      target: { value: "channel verified" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Konfirmasi ulangi thumbnail" }));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      path: `/api/v1/owner/publications/${publication.id}/thumbnail/retry`,
      body: { reason: "channel verified" },
    });
  });

  it("links the uploaded video and says when no adapter picked the handoff up", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          publications: [
            {
              ...publication,
              upload_state: "PUBLISHED",
              remote_url: "https://www.youtube.com/watch?v=abc",
            },
            { ...publication, id: "7".repeat(36), destination: "tiktok-science" },
          ],
        },
      ],
      next: null,
    };
    window.location.hash = "#/qc";
    render(<App />);

    const link = await screen.findByRole("link", { name: /Buka video/ });
    expect(link.getAttribute("href")).toBe("https://www.youtube.com/watch?v=abc");
    expect(screen.getByText("Belum ada adapter yang mengunggahnya.")).toBeTruthy();
  });

  it("lets one Instagram login be checked, picked, and given to a destination", async () => {
    const account: Schemas["AccountOut"] = {
      id: "ig-main",
      platform: "instagram",
      label: "Instagram utama",
      state: "choose",
      handle: null,
      remote_id: null,
      verified_at: null,
      token_expires_at: NOW,
      permissions: {},
      destinations: [],
    };
    replies["GET /api/v1/owner/publishing-accounts"] = [account];
    replies["GET /api/v1/owner/destinations"] = [
      { ...knownDestination("ig-science", "science"), platform: "instagram" },
    ];
    replies["POST /api/v1/owner/publishing-accounts/ig-main/check"] = {
      account,
      choices: [
        { remote_id: "1", handle: "satu" },
        { remote_id: "2", handle: "dua" },
      ],
    };
    replies["PATCH /api/v1/owner/destinations/ig-science"] = knownDestination("ig-science", "science");
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Periksa akun ig-main" }));
    fireEvent.click(await screen.findByRole("button", { name: "@dua" }));
    await waitFor(() => expect(sent.at(-1)?.body).toEqual({ remote_id: "2" }));

    fireEvent.click(await screen.findByRole("button", { name: "Kelola ig-science" }));
    // Its login is the shared one: no secret of its own, and none of the YouTube defaults.
    expect(screen.queryByRole("button", { name: /kredensial ig-science/ })).toBeNull();
    expect(screen.queryByLabelText("Kategori")).toBeNull();
    fireEvent.change(await screen.findByLabelText("Akun publikasi"), { target: { value: "ig-main" } });
    await waitFor(() => expect(sent.at(-1)?.body).toEqual({ account_id: "ig-main" }));
  });

  it("starts the Google login for a YouTube destination and reports the outcome", async () => {
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube-science", "science", "credential_missing")];
    replies["GET /api/v1/owner/settings"] = {
      intake_workflow_key: null,
      storage_provider: "filesystem",
      max_artifact_bytes: 1000,
      session_seconds: 28800,
      heartbeat_interval_seconds: 10,
      lease_seconds: 60,
      max_executions: 3,
      timeouts_seconds: {},
    };
    replies["POST /api/v1/owner/destinations/youtube-science/connect"] = {
      authorization_url: "about:blank#login",
    };
    window.location.hash = "#/pengaturan/oauth-berhasil";
    render(<App />);

    expect(await screen.findByText(/Akun tersambung/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Kelola youtube-science" }));
    fireEvent.click(button("Sambungkan youtube-science ke Google"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/destinations/youtube-science/connect",
      csrf: "t-1",
    });
  });
});

describe("TikTok targets in a review", () => {
  const tiktokTarget = {
    platform: "tiktok",
    destination_id: "tiktok-science",
    label: "TikTok sains",
    readiness: "ready",
    state: "ready" as const,
    provider: "zernio" as const,
  };
  const plan: Schemas["PublicationPlan"] = {
    ...manualPlan,
    mode: "planned",
    brand_id: "science",
    targets: [
      { platform: "youtube", destination_id: "youtube-science", label: "Kanal sains", readiness: "ready", state: "ready" },
      { platform: "instagram", destination_id: "ig-science", label: "Instagram sains", readiness: "ready", state: "ready" },
      tiktokTarget,
    ],
    approve: ["youtube-science", "ig-science", "tiktok-science"],
  };
  const view = (over: Partial<Schemas["TargetPlanView"]> = {}): Schemas["TargetPlanView"] => ({
    account_id: "tiktok-main",
    account_remote_id: "7000000000000000001",
    ai_generated: null,
    artifact_id: review.artifact.id,
    brand_organic: false,
    branded_content: false,
    caption: "A TikTok story",
    destination_id: "tiktok-science",
    disable_comment: false,
    disable_duet: false,
    disable_stitch: false,
    document: {},
    issues: [],
    label: "TikTok sains",
    mode: null,
    platform: "tiktok",
    provider: "zernio",
    publish_at: null,
    sha256: "a".repeat(64),
    snapshot_version: "v1",
    thumbnail_offset_ms: null,
    ...over,
  });
  const preview = (target: Schemas["TargetPlanView"]) => ({
    ...plan,
    target_plans: { "tiktok-science": target },
  });

  it("previews TikTok, requires the label, and sends the previewed snapshot version", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/publication-plan"] = plan;
    replies["POST /api/v1/owner/publication-plan/preview"] = preview(
      view({
        issues: [
          { code: "tiktok.disclosure_missing", field: "ai_generated", message: "Say if AI-generated", warning: false },
        ],
      }),
    );
    replies["POST /api/v1/owner/publication-approvals"] = { publication_ids: [] };
    window.location.hash = "#/qc";
    render(<App />);

    const ai = (await screen.findByLabelText("Label konten AI TikTok sains")) as HTMLSelectElement;
    // YouTube and Instagram have no TikTok plan, so only TikTok gets one.
    expect(screen.getAllByRole("group", { name: /^TikTok ·/ })).toHaveLength(1);
    // Approving is what makes it public: there is no separate audience step.
    expect(screen.queryByLabelText(/Mode TikTok/)).toBeNull();
    const publish = button("Setujui & terbitkan");
    // The button is off before the preview arrives too, so wait for the preview itself.
    expect(await screen.findByText(/Akun tiktok-main/)).toBeTruthy();
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/ID bisnis/)).toBeTruthy();
    expect(screen.getByText("A TikTok story")).toBeTruthy();

    // Not enough yet: the AI label is still missing.
    replies["POST /api/v1/owner/publication-plan/preview"] = preview(
      view({
        mode: "public",
        publish_at: "2027-01-09T12:00:00Z",
        issues: [{ code: "tiktok.disclosure_missing", field: "ai_generated", message: "Say if AI-generated", warning: false }],
      }),
    );
    fireEvent.change(screen.getByLabelText("Jadwal tayang (zona waktu browser ini)"), {
      target: { value: "2027-01-09T19:00" },
    });
    expect(
      await screen.findByText(
        `Setara ${wib(new Date("2027-01-09T19:00").toISOString())}; dikirim ke API sebagai waktu UTC.`,
      ),
    ).toBeTruthy();

    const partly = (await screen.findByRole("button", { name: "Setujui 3 tujuan · TikTok publik 19.00 WIB" })) as HTMLButtonElement;
    await waitFor(() => expect(partly.disabled).toBe(true));

    replies["POST /api/v1/owner/publication-plan/preview"] = preview(
      view({
        mode: "public",
        ai_generated: false,
        publish_at: "2027-01-09T12:00:00Z",
        snapshot_version: "v2",
      }),
    );
    fireEvent.change(ai, { target: { value: "no" } });
    const ready = (await screen.findByRole("button", { name: "Setujui 3 tujuan · TikTok publik 19.00 WIB" })) as HTMLButtonElement;
    await waitFor(() => expect(ready.disabled).toBe(false));

    // One explicit click decides for all three targets: no checkbox and no second dialog.
    expect(screen.queryByLabelText(/Saya sudah memeriksa video final/)).toBeNull();
    expect(screen.getByRole("link", { name: "Konfirmasi Penggunaan Musik" })).toBeTruthy();
    fireEvent.click(ready);
    fireEvent.click(ready);
    await waitFor(() =>
      expect(sent.some((call) => call.path === "/api/v1/owner/publication-approvals")).toBe(true),
    );
    expect(sent.filter((call) => call.path === "/api/v1/owner/publication-approvals")).toHaveLength(1);
    const approval = sent.find((call) => call.path === "/api/v1/owner/publication-approvals")!;
    const body = approval.body as {
      destinations: string[];
      publish_at: string | null;
      target_plans: Record<string, Record<string, unknown>>;
    };
    expect(body.destinations).toEqual(["youtube-science", "ig-science", "tiktok-science"]);
    expect(body.publish_at).toBe(new Date("2027-01-09T19:00").toISOString());
    expect(body.target_plans["tiktok-science"]).toEqual({
      mode: "public",
      brand_organic: false,
      branded_content: false,
      ai_generated: false,
      allow_comment: false,
      allow_duet: false,
      allow_stitch: false,
      thumbnail_offset_ms: null,
      snapshot_version: "v2",
    });
  });

  it("shows the AI label the package already has and sends that same value", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/publication-plan"] = plan;
    replies["POST /api/v1/owner/publication-plan/preview"] = preview(view({ mode: "public", ai_generated: false }));
    replies["POST /api/v1/owner/publication-approvals"] = { publication_ids: [] };
    window.location.hash = "#/qc";
    render(<App />);

    const ai = (await screen.findByLabelText("Label konten AI TikTok sains")) as HTMLSelectElement;
    await waitFor(() => expect(ai.value).toBe("no"));
    const publish = (await screen.findByRole("button", { name: /Setujui 3 tujuan/ })) as HTMLButtonElement;
    await waitFor(() => expect(publish.disabled).toBe(false));
    fireEvent.click(publish);
    await waitFor(() =>
      expect(sent.some((call) => call.path === "/api/v1/owner/publication-approvals")).toBe(true),
    );
    const approval = sent.find((call) => call.path === "/api/v1/owner/publication-approvals")!;
    expect(approval.body).toMatchObject({
      target_plans: { "tiktok-science": { mode: "public", ai_generated: false } },
    });
  });

  it("renders the TikTok review in English", async () => {
    replies["GET /api/v1/owner/preferences"] = {
      locale: "en",
      default: "en",
      options: ["en", "id"],
      updated_at: null,
    };
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/publication-plan"] = plan;
    replies["POST /api/v1/owner/publication-plan/preview"] = preview(
      view({
        mode: "public",
        publish_at: "2027-01-09T12:00:00Z",
        issues: [{ code: "tiktok.disclosure_missing", field: "ai_generated", message: "Say if AI-generated", warning: false }],
      }),
    );
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByText("TikTok targets: labels and interactions")).toBeTruthy();
    expect(screen.getByLabelText("AI content label TikTok sains")).toBeTruthy();
    expect(
      await screen.findByText("TikTok takes no schedule from the API: the system holds the upload and sends it at that time.", { exact: false }),
    ).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Approve 3 targets · TikTok public 19.00 WIB" })).toBeTruthy();
  });

  it("offers no direct TikTok login, setting or credential in Publishing settings", async () => {
    const account: Schemas["AccountOut"] = {
      id: "tiktok-main",
      platform: "tiktok",
      label: "TikTok utama",
      state: "ready",
      handle: "sains",
      remote_id: "7000000000000000001",
      verified_at: NOW,
      token_expires_at: NOW,
      permissions: { public: false, draft: true, max_video_post_duration_sec: 180 },
      destinations: ["tiktok-science"],
    };
    replies["GET /api/v1/owner/publishing-accounts"] = [account];
    replies["GET /api/v1/owner/production-options"] = {
      ...productionOptions,
      publishing_platforms: ["youtube", "instagram", "tiktok"],
      account_platforms: ["instagram", "tiktok"],
    };
    replies["POST /api/v1/owner/publishing-accounts/tiktok-main/connect"] = {
      authorization_url: "about:blank#tiktok",
    };
    replies["GET /api/v1/owner/managed-settings"] = ["publish.tiktok.enabled", "publish.other"].map((key) => ({
      key, group: "Publikasi", category: "penerbitan", level: "basic", title: key, help: "", unit: "",
      source: "environment", description: key, hint: "a value", stored: null, environment: "x", effective: "x",
    }));
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    expect(await screen.findByRole("region", { name: "Koneksi TikTok (Zernio)" })).toBeTruthy();
    expect(screen.queryByRole("article", { name: "Akun tiktok-main" })).toBeNull();
    expect(document.body.innerHTML).toContain("publish.other");
    expect(document.body.innerHTML).not.toMatch(/TikTok native|publish\.tiktok/i);
    expect(screen.queryByRole("button", { name: "Sambungkan akun tiktok-main" })).toBeNull();
    expect(writes()).toEqual([]);
    expect(sent.some((call) => call.path.includes("/publishing-accounts/tiktok-main/connect"))).toBe(false);
    expect(sent.some((call) => call.path.includes("/business/video/publish"))).toBe(false);
  });
});

describe("navigation and the owner", () => {
  const shell = (container: HTMLElement) => container.querySelector(".app") as HTMLElement;

  it("names the owner as authentik did, with initials and no invented role", async () => {
    replies["GET /api/v1/owner/session"] = {
      subject: "sub",
      display_name: "Ada Owner",
      csrf_token: "t-1",
    };
    render(<App />);

    expect(await screen.findByText("Ada Owner")).toBeTruthy();
    expect(screen.getByText("AO")).toBeTruthy();
    expect(screen.queryByText(/Admin/)).toBeNull();
  });

  it("opens and closes the drawer on a phone with its button, Escape, and a navigation", async () => {
    stubWidth(390);
    const { container } = render(<App />);
    const toggle = await screen.findByRole("button", { name: "Menu" });

    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("navigation", { name: "Menu utama" })).toBeNull();
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(shell(container).classList.contains("menu-open")).toBe(true);

    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => expect(toggle.getAttribute("aria-expanded")).toBe("false"));
    await waitFor(() => expect(document.activeElement).toBe(toggle));

    fireEvent.click(toggle);
    window.location.hash = "#/jobs";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await waitFor(() => expect(toggle.getAttribute("aria-expanded")).toBe("false"));
  });

  it("starts folded on a tablet and open on a desktop until the owner chooses", async () => {
    stubWidth(1050);
    const tablet = render(<App />);
    await screen.findByRole("button", { name: "Tampilkan menu" });
    expect(shell(tablet.container).classList.contains("folded")).toBe(true);
    fireEvent.click(button("Tampilkan menu"));
    expect(window.localStorage.getItem("ve.sidebar")).toBe("open");
    expect(shell(tablet.container).classList.contains("folded")).toBe(false);
    tablet.unmount();
    window.localStorage.clear();

    stubWidth(1440);
    const desktop = render(<App />);
    await screen.findByRole("button", { name: "Ciutkan sidebar" });
    expect(shell(desktop.container).classList.contains("folded")).toBe(false);
  });

  it("links the logo home and the integrations to their settings tabs", async () => {
    window.location.hash = "#/jobs";
    render(<App />);

    const home = await screen.findByRole("link", { name: /^Video Engines.+ke Ringkasan$/ });
    expect(home.getAttribute("href")).toBe("#/ringkasan");
    const shortcuts = screen.getByRole("navigation", { name: "Pintasan integrasi" });
    expect(within(shortcuts).getByRole("link", { name: "YouTube" }).getAttribute("href")).toBe(
      "#/pengaturan/publikasi",
    );
    expect(within(shortcuts).getByRole("link", { name: "Telegram" }).getAttribute("href")).toBe(
      "#/pengaturan/notifikasi",
    );
  });

  it("folds the sidebar, remembers it in this browser, and survives blocked storage", async () => {
    // The jsdom of Vitest 5 answers matchMedia as a 1024px screen, which starts the sidebar folded.
    stubWidth(1440);
    const first = render(<App />);
    // What only an operator needs sits in one closed group, which its own pages open.
    const group = (await screen.findByText("Teknis")).closest("details") as HTMLDetailsElement;
    expect(group.open).toBe(false);
    expect(within(group).getByRole("link", { name: "Worker" })).toBeTruthy();
    expect(within(group).queryByRole("link", { name: "Studio" })).toBeNull();
    window.location.hash = "#/workers";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await waitFor(() => expect(group.open).toBe(true));
    fireEvent.click(await screen.findByRole("button", { name: "Ciutkan sidebar" }));

    expect(shell(first.container).classList.contains("folded")).toBe(true);
    expect(window.localStorage.getItem("ve.sidebar")).toBe("folded");
    expect(screen.getByRole("button", { name: "Tampilkan menu" })).toBeTruthy();
    // A folded link keeps its name for screen readers.
    const menu = screen.getByRole("navigation", { name: "Menu utama" });
    expect(within(menu).getByRole("link", { name: "Grafik Task" })).toBeTruthy();
    first.unmount();

    const again = render(<App />);
    await screen.findByRole("button", { name: "Tampilkan menu" });
    expect(shell(again.container).classList.contains("folded")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Tampilkan menu" }));
    expect(window.localStorage.getItem("ve.sidebar")).toBe("open");
    again.unmount();

    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const blocked = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Ciutkan sidebar" }));
    expect(shell(blocked.container).classList.contains("folded")).toBe(true);
  });
});

/** What the server says for the groups these tests use (setting_labels.GROUP_CATEGORY). */
const CATEGORY_OF_GROUP: Record<string, string> = {
  Notifikasi: "notifikasi",
  Publikasi: "penerbitan",
  Intake: "sistem",
  "Studio: Produksi": "video",
  "Visual: Akuisisi": "ai",
  "Visual: Model 3D": "video",
};

describe("settings tabs", () => {
  const setting = (key: string, group: string, stored: string | null = null) => ({
    key,
    group,
    category: CATEGORY_OF_GROUP[group] ?? "sistem",
    level: "basic",
    title: key,
    help: "",
    unit: "",
    source: stored === null ? "environment" : "ui",
    description: key,
    hint: "a value",
    stored,
    environment: "env-value",
    effective: stored ?? "env-value",
  });

  it.each([
    ["en", "Send daily digest", "Daily delivery time", "Monday"],
    ["id", "Kirim ringkasan harian", "Waktu ringkasan harian", "Senin"],
  ])("shows notification preferences in %s", async (locale, label, time, day) => {
    replies["GET /api/v1/owner/preferences"] = {
      locale, default: "en", options: ["en", "id"], updated_at: null,
    };
    replies["GET /api/v1/owner/managed-settings"] = [
      { ...setting("notify.daily", "Notifikasi", "true"), allowed_values: ["true", "false"] },
      { ...setting("notify.weekday", "Notifikasi", "Monday"), allowed_values: ["Monday"] },
      { ...setting("notify.daily_at", "Notifikasi", "07:00"), hint: "HH:MM" },
    ];
    window.location.hash = "#/pengaturan/notifikasi";
    render(<App />);
    expect(await screen.findByRole("combobox", { name: label })).toHaveProperty("value", "true");
    expect(screen.getByLabelText(time)).toHaveProperty("type", "time");
    expect(screen.getByRole("option", { name: day })).toBeTruthy();
  });

  it("keeps edits across tabs and sends them only from the save bar", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("notify.telegram_chat_id", "Notifikasi", "100000"),
      setting("publish.youtube.category_id", "Publikasi"),
    ];
    replies["PUT /api/v1/owner/managed-settings/notify.telegram_chat_id"] = new Response(null, {
      status: 204,
    });
    window.location.hash = "#/pengaturan/notifikasi";
    render(<App />);
    const field = () =>
      screen.getByRole("textbox", { name: /Chat Telegram penerima/ }) as HTMLInputElement;

    await screen.findByText("Belum ada perubahan");
    expect(button("Simpan perubahan")).toHaveProperty("disabled", true);
    fireEvent.change(field(), { target: { value: "200000" } });
    expect(screen.getByText("1 perubahan belum disimpan")).toBeTruthy();
    expect(writes()).toEqual([]);

    window.location.hash = "#/pengaturan/publikasi";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await screen.findByRole("textbox", { name: /ID kategori YouTube/ });
    window.location.hash = "#/pengaturan/notifikasi";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await waitFor(() => expect(field().value).toBe("200000"));

    fireEvent.click(button("Simpan perubahan"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { value: "200000" }, csrf: "t-1" });
    expect(await screen.findByText("Tersimpan.")).toBeTruthy();
  });

  it("makes a token for an outside agent once, revokes it, and says what a submission waits for", async () => {
    const client = { name: "codex-laptop", active: true, created_at: NOW, revoked_at: null, submissions: 1, last_submission_at: NOW };
    replies["GET /api/v1/owner/studio/editorial-clients"] = [client];
    replies["GET /api/v1/owner/studio/submissions"] = [
      {
        submission_id: JOB,
        client: "codex-laptop",
        status: "blocked",
        video_id: "es-mengapung_id_short_std",
        title: "Kenapa Es Mengapung?",
        video_url: "/#/studio/es-mengapung_id_short_std",
        preset_key: "science-id-short",
        language: "id",
        submitted_at: NOW,
        progress: null,
        reason_code: null,
        waiting_visuals: ["glacier"],
        next_step: { code: "owner_visual", message: "" },
        source: { agent: "codex", agent_version: "1.2" },
      },
    ];
    replies["POST /api/v1/owner/studio/editorial-clients"] = json({ name: "lab-agent", token: "secret-once" }, 201);
    replies["DELETE /api/v1/owner/studio/editorial-clients/codex-laptop"] = new Response(null, { status: 204 });
    window.location.hash = "#/pengaturan/intake";
    render(<App />);

    const link = await screen.findByRole("link", { name: "Kenapa Es Mengapung?" });
    expect(link.getAttribute("href")).toBe("#/studio/es-mengapung_id_short_std");
    expect(screen.getByText(/Visual ini belum ada: glacier/)).toBeTruthy();
    expect(screen.getByText("menurut pengirim: codex 1.2")).toBeTruthy();
    // The API asked for a token, so the address is open and there is nothing to warn about.
    expect(screen.queryByText(/tidak menerima kiriman agen luar/)).toBeNull();

    fireEvent.change(screen.getByLabelText("Nama agen baru"), { target: { value: " Lab Agent " } });
    fireEvent.click(button("Buat token"));
    expect(await screen.findByText("secret-once")).toBeTruthy();
    expect(writes()[0]).toMatchObject({ csrf: "t-1", body: { name: "lab-agent" } });
    fireEvent.click(button("Sudah saya simpan"));
    expect(screen.queryByText("secret-once")).toBeNull();

    fireEvent.click(button("Cabut"));
    expect(writes()).toHaveLength(1);
    fireEvent.click(button("Ya, cabut"));
    expect(await screen.findByText("Token codex-laptop dicabut.")).toBeTruthy();

    replies["POST /api/v1/owner/studio/editorial-clients"] = json(
      { error: { code: "studio.client_exists", message: "This name is in use" } },
      409,
    );
    fireEvent.change(screen.getByLabelText("Nama agen baru"), { target: { value: "codex-laptop" } });
    fireEvent.click(button("Buat token"));
    expect(await screen.findByText(/Nama ini sudah dipakai/)).toBeTruthy();
  });

  it("tells an owner when the host hides the agent address, and an operator whose page it is", async () => {
    replies["GET /api/v1/studio/editorial/capabilities"] = new Response("Not found", { status: 404 });
    window.location.hash = "#/pengaturan/intake";
    const view = render(<App />);
    expect(await screen.findByText(/tidak menerima kiriman agen luar/)).toBeTruthy();
    expect(screen.getByText(/Belum ada agen/)).toBeTruthy();
    view.unmount();

    replies["GET /api/v1/owner/studio/editorial-clients"] = json({ error: { code: "auth.forbidden", message: "no" } }, 403);
    render(<App />);
    expect(await screen.findByText(/Hanya pemilik yang bisa melihat dan mengatur agen/)).toBeTruthy();
  });

  it("creates a Telegram link code from the notification settings", async () => {
    replies["POST /api/v1/owner/telegram/link-code"] = {
      code: "abc",
      command: "/link abc",
      expires_at: NOW,
    };
    window.location.hash = "#/pengaturan/notifikasi";
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /Buat kode tautan/ }));
    expect(await screen.findByText("/link abc")).toBeTruthy();
    expect(sent.some((item) => item.path === "/api/v1/owner/telegram/link-code")).toBe(true);
  });

  it("shows the problem report before it can be copied or downloaded", async () => {
    replies["GET /api/v1/owner/support-report"] = { text: "# Report\n- agent.timeout" };
    replies["GET /api/v1/owner/settings"] = {
      storage_provider: "filesystem",
      max_artifact_bytes: 1_000_000,
      session_seconds: 28_800,
    };
    window.location.hash = "#/pengaturan/lanjutan";
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Buat laporan" }));
    const shown = (await screen.findByLabelText("Isi laporan")) as HTMLTextAreaElement;
    expect(shown.value).toContain("agent.timeout");
    const file = screen.getByRole("link", { name: "Unduh laporan" });
    expect(decodeURIComponent(file.getAttribute("href") ?? "")).toContain(shown.value);
    expect(file.getAttribute("download")).toBe("video-engines-report.md");
  });

  it("stores the account's language and offers only the values the API accepts", async () => {
    replies["GET /api/v1/owner/settings"] = {
      storage_provider: "filesystem",
      max_artifact_bytes: 1_000_000,
      session_seconds: 28_800,
    };
    replies["PUT /api/v1/owner/preferences"] = {
      locale: "en",
      default: "id",
      options: ["en", "id"],
      updated_at: NOW,
    };
    window.location.hash = "#/pengaturan/lanjutan";
    render(<App />);
    const english = await screen.findByRole("button", { name: "English" });
    expect(screen.getByRole("button", { name: "Bahasa Indonesia" }).getAttribute("aria-pressed")).toBe(
      "true",
    );

    fireEvent.click(english);
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ method: "PUT", body: { locale: "en" }, csrf: "t-1" });
    await waitFor(() => expect(english.getAttribute("aria-pressed")).toBe("true"));
  });

  it("draws the whole dashboard in the account's English, and switches back without losing the page", async () => {
    replies["GET /api/v1/owner/preferences"] = {
      locale: "en",
      default: "en",
      options: ["en", "id"],
      updated_at: null,
    };
    replies["GET /api/v1/owner/settings"] = {
      storage_provider: "filesystem",
      max_artifact_bytes: 1_000_000,
      session_seconds: 28_800,
    };
    replies["PUT /api/v1/owner/preferences"] = {
      locale: "id",
      default: "en",
      options: ["en", "id"],
      updated_at: NOW,
    };
    window.location.hash = "#/pengaturan/lanjutan";
    render(<App />);

    expect(await screen.findByRole("link", { name: "Inventory" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Main menu" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "English" })).toBeTruthy();
    expect(screen.getByText("Dates and numbers follow this choice.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Inventaris" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Indonesian" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Inventaris" })).toBeTruthy());
    expect(window.location.hash).toBe("#/pengaturan/lanjutan");
  });

  it("sends a test message and says what came of it", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [];
    replies["POST /api/v1/owner/notifications/test"] = {
      outcome: "sent",
      channels: ["telegram"],
      notification_id: 7,
      error_code: null,
    };
    window.location.hash = "#/pengaturan/notifikasi";
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Kirim pesan uji" }));
    expect(await screen.findByText(/Terkirim lewat telegram/)).toBeTruthy();
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({ csrf: "t-1" });

    replies["POST /api/v1/owner/notifications/test"] = {
      outcome: "failed",
      channels: ["telegram"],
      notification_id: 8,
      error_code: "telegram.HTTPStatusError",
    };
    fireEvent.click(button("Kirim pesan uji"));
    expect(await screen.findByText(/Gagal terkirim \(telegram.HTTPStatusError\)/)).toBeTruthy();
  });

  it("uses server-supplied animation values and can save them", async () => {
    const key = "studio.animation.2d_enabled";
    replies["GET /api/v1/owner/managed-settings"] = [{
      ...setting(key, "Studio: Produksi"), environment: "false", effective: "false",
      allowed_values: ["true", "false"],
    }];
    replies[`PUT /api/v1/owner/managed-settings/${key}`] = new Response(null, { status: 204 });
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    const field = await screen.findByRole("combobox", { name: /Animasi 2D/ });
    // The renderer capabilities of the video page come with it.
    expect(screen.getByText("2 fitur, 1 template 3D")).toBeTruthy();
    expect(within(field).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Nilai server: Nonaktif", "Aktif", "Nonaktif",
    ]);
    fireEvent.change(field, { target: { value: "true" } });
    fireEvent.click(button("Simpan perubahan"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ value: "true" });
  });

  it("saves one shared chat router without requiring a fallback or retyping its key", async () => {
    const legacy = { base_url: "https://chat.invalid/v1", model: "main" };
    replies["GET /api/v1/owner/chat-routes"] = { routes: [], legacy, max_routes: 3, url_limit: 200, key_limit: 8000, model_pattern: "^.+$" };
    replies["PUT /api/v1/owner/chat-routes"] = {};
    window.location.hash = "#/pengaturan/ai";
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Gunakan router akuisisi" }));
    fireEvent.click(screen.getByRole("button", { name: "Simpan router chat" }));
    await waitFor(() => expect(writes()[0]?.body).toEqual([legacy]));
    expect(await screen.findByText(/Pengaturan chat disimpan\./)).toBeTruthy();
    // The first setup ends where the person wanted to go.
    expect(screen.getByRole("link", { name: "Lanjut membuat video" }).getAttribute("href")).toBe("#/studio/baru");
  });

  const imageRoutes = (primary: object, fallback: object = { base_url: "", model: "", key_present: false }) => ({
    primary, fallback, url_limit: 200, key_limit: 8000, model_pattern: "^.+$",
  });

  it("keeps the address, key and model of the image AI together and saves them in one request", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("studio.image.base_url", "Studio: Produksi", "https://a.invalid/v1"),
      setting("studio.image.model", "Studio: Produksi", "gpt-image-1"),
      setting("studio.render.renderer", "Studio: Produksi"),
    ];
    replies["GET /api/v1/owner/credentials"] = [
      { name: "studio.image_api_key", label: "Image router API key", present: true, updated_at: NOW },
    ];
    replies["GET /api/v1/owner/image-routes"] = imageRoutes({ base_url: "https://a.invalid/v1", model: "gpt-image-1", key_present: true });
    replies["POST /api/v1/owner/image-router/test"] = { outcome: "ok", error_code: null, models: ["gpt-image-1", "imagen-4"] };
    replies["PUT /api/v1/owner/image-routes/primary"] = new Response(null, { status: 204 });
    window.location.hash = "#/pengaturan/ai";
    render(<App />);
    let card = within(await screen.findByRole("form", { name: "AI gambar" }));
    // The connection has one place: no loose key card, no loose address or model field.
    expect(screen.queryByRole("button", { name: /^Ganti / })).toBeNull();
    expect(screen.getAllByDisplayValue("https://a.invalid/v1")).toHaveLength(1);

    // The saved key serves its own address, so a test and a save need no key.
    let key = card.getByLabelText("Kunci API untuk URL ini") as HTMLInputElement;
    expect(key.required).toBe(false);
    fireEvent.click(card.getByRole("button", { name: "Uji koneksi" }));
    expect(await card.findByText("Tersambung. 2 model tersedia.")).toBeTruthy();
    expect(writes()[0]).toMatchObject({ csrf: "t-1", body: { base_url: "https://a.invalid/v1", model: "gpt-image-1" } });

    // A test alone changes nothing, so there is nothing to save.
    expect(card.queryByText("Perubahan belum disimpan")).toBeNull();
    expect((card.getByRole("button", { name: "Simpan koneksi" }) as HTMLButtonElement).disabled).toBe(true);

    // An edit says it is unsaved, survives another tab, and asks before another page.
    fireEvent.change(card.getByLabelText("Model"), { target: { value: "other" } });
    expect(card.getByText("Perubahan belum disimpan")).toBeTruthy();
    expect(screen.getByText("Koneksi AI belum disimpan. Simpan di kartunya.")).toBeTruthy();
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    act(() => { window.location.hash = "#/pengaturan/intake"; });
    await waitFor(() => expect(screen.queryByRole("form", { name: "AI gambar" })).toBeNull());
    act(() => { window.location.hash = "#/pengaturan/ai"; });
    const again = within(await screen.findByRole("form", { name: "AI gambar" }));
    expect(ask).not.toHaveBeenCalled();
    expect((again.getByLabelText("Model") as HTMLInputElement).value).toBe("other");
    act(() => { window.location.hash = "#/jobs"; });
    await waitFor(() => expect(window.location.hash).toBe("#/pengaturan/ai"));
    expect(ask).toHaveBeenCalledTimes(1);
    ask.mockRestore();
    fireEvent.click(again.getByRole("button", { name: "Buang perubahan" }));
    expect((again.getByLabelText("Model") as HTMLInputElement).value).toBe("gpt-image-1");
    expect(again.queryByText("Perubahan belum disimpan")).toBeNull();
    card = within(screen.getByRole("form", { name: "AI gambar" }));
    key = card.getByLabelText("Kunci API untuk URL ini") as HTMLInputElement;

    // Another address drops the typed key and asks for its own.
    fireEvent.change(key, { target: { value: "typed" } });
    fireEvent.change(card.getByLabelText("URL router"), { target: { value: "https://b.invalid/v1" } });
    expect(key.required).toBe(true);
    expect(key.value).toBe("");
    fireEvent.change(key, { target: { value: "new-key" } });
    fireEvent.change(card.getByLabelText("Model"), { target: { value: "imagen-4" } });
    fireEvent.click(card.getByRole("button", { name: "Simpan koneksi" }));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].body).toEqual({ base_url: "https://b.invalid/v1", model: "imagen-4", api_key: "new-key" });

    // Deleting is announced: the button that had the focus is gone afterwards.
    replies["DELETE /api/v1/owner/image-routes/primary"] = new Response(null, { status: 204 });
    fireEvent.click(card.getByRole("button", { name: "Hapus AI gambar" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Hapus" }));
    expect(await card.findByText("Dihapus.")).toBeTruthy();
  });

  it("says why an image connection test failed and warns when the fallback shares the router", async () => {
    const route = { base_url: "https://a.invalid/v1", model: "m", key_present: true };
    replies["GET /api/v1/owner/image-routes"] = imageRoutes(route, route);
    replies["POST /api/v1/owner/image-router/test"] = { outcome: "failed", error_code: "image.key_rejected", models: [] };
    window.location.hash = "#/pengaturan/ai";
    render(<App />);
    expect(await screen.findByText(/cadangan ikut mati/)).toBeTruthy();
    const card = within(screen.getByRole("form", { name: "Penyedia gambar cadangan" }));
    fireEvent.click(card.getByRole("button", { name: "Uji koneksi" }));
    expect(await card.findByText(/Router menolak kunci API/)).toBeTruthy();

    // Deleting the fallback leaves its section open, so the confirmation stays in sight.
    replies["DELETE /api/v1/owner/image-routes/fallback"] = new Response(null, { status: 204 });
    replies["GET /api/v1/owner/image-routes"] = imageRoutes(route);
    fireEvent.click(card.getByRole("button", { name: "Hapus Penyedia gambar cadangan" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Hapus" }));
    await waitFor(() => expect(screen.queryByText(/cadangan ikut mati/)).toBeNull());
    expect(screen.getByText("Dihapus.").closest("details")?.open).toBe(true);
  });

  it("tells an account that is not the owner so, instead of showing a raw refusal", async () => {
    const refused = () => new Response(JSON.stringify({ error: { code: "auth.forbidden", message: "This account is not allowed to perform that action" } }), { status: 403, headers: { "Content-Type": "application/json" } });
    replies["GET /api/v1/owner/managed-settings"] = [setting("studio.render.renderer", "Studio: Produksi")];
    replies["GET /api/v1/owner/credentials"] = refused();
    replies["GET /api/v1/owner/chat-routes"] = refused();
    replies["GET /api/v1/owner/image-routes"] = refused();
    window.location.hash = "#/pengaturan/ai";
    render(<App />);
    expect(await screen.findByText(/Hanya pemilik yang bisa melihat dan mengubah koneksi AI/)).toBeTruthy();
    expect(await screen.findByRole("link", { name: /AI & Biaya/ })).toBeTruthy();
    expect(screen.queryByText("auth.forbidden")).toBeNull();
    expect(screen.queryByText(/Memuat pengaturan/)).toBeNull();
  });

  const visionSettings = (
    overrides: Partial<Schemas["VisionRouteSettings"]> = {},
  ): Schemas["VisionRouteSettings"] => ({
    mode: "inherit",
    dedicated: null,
    effective: null,
    status: "missing",
    error_code: "vision.unconfigured",
    url_limit: 200,
    model_pattern: "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$",
    key_limit: 3724,
    ...overrides,
  });
  const savedVision = visionSettings({
    mode: "dedicated",
    dedicated: { base_url: "https://vision.invalid/v1", model: "vision/model", key_present: true },
    effective: {
      source: "dedicated",
      base_url: "https://vision.invalid/v1",
      model: "vision/model",
      key_present: true,
      fallback_count: 0,
    },
    status: "ready",
    error_code: null,
  });

  it("shows the inherited vision route and tests only the primary with fallbacks labeled", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    replies["GET /api/v1/owner/model3d-vision-route"] = visionSettings({
      effective: {
        source: "chat_primary",
        base_url: "https://chat.invalid/v1",
        model: "judge/override",
        key_present: true,
        fallback_count: 2,
      },
      status: "ready",
      error_code: null,
    });
    replies["POST /api/v1/owner/model3d-vision-route/test"] = {
      outcome: "ok",
      error_code: null,
      model: "judge/override",
      source: "chat_primary",
      latency_ms: 42,
      vision_verified: true,
    };
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    const card = within(await screen.findByRole("form", { name: "Koneksi visi" }));
    expect(screen.getByText("Model override untuk penulisan resep / visi warisan")).toBeTruthy();
    expect(card.getByText("https://chat.invalid/v1")).toBeTruthy();
    expect(card.getByText("judge/override")).toBeTruthy();
    expect(card.getByText("Router teks utama bersama")).toBeTruthy();
    expect(card.getByText("Terkonfigurasi")).toBeTruthy();
    expect(
      (card.getByRole("radio", { name: "Warisi router teks bersama" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(card.queryByLabelText("URL router")).toBeNull();
    // Nothing is probed or listed on load.
    expect(writes()).toEqual([]);

    fireEvent.click(card.getByRole("button", { name: "Tes model visi" }));
    expect(
      await card.findByText("Terverifikasi dalam 42 ms: judge/override membaca gambar dengan benar."),
    ).toBeTruthy();
    expect(writes()).toHaveLength(1);
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/model3d-vision-route/test",
      body: null,
      csrf: "t-1",
    });
    expect(
      card.getByText(
        /Rute tersimpan: https:\/\/chat\.invalid\/v1 · judge\/override · Sumber: Router teks utama bersama · Hanya router utama yang diuji; 2 router cadangan tidak diuji/,
      ),
    ).toBeTruthy();

    replies["POST /api/v1/owner/model3d-vision-route/test"] = {
      outcome: "failed",
      error_code: "vision.image_check_failed",
      model: "judge/override",
      source: "chat_primary",
      latency_ms: 15,
      vision_verified: false,
    };
    fireEvent.click(card.getByRole("button", { name: "Tes model visi" }));
    expect(await card.findByText(/Gagal dalam 15 ms \(vision.image_check_failed\)/)).toBeTruthy();
    expect(card.getByText(/Model tidak membaca gambar dengan benar/)).toBeTruthy();
  });

  it("keeps the dedicated vision route write-only, invalidates stale results, and saves atomically", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    replies["GET /api/v1/owner/model3d-vision-route"] = savedVision;
    replies["POST /api/v1/owner/model3d-vision-route/models"] = {
      outcome: "ok",
      error_code: null,
      models: ["vision/model", "vision/large"],
    };
    replies["POST /api/v1/owner/model3d-vision-route/test"] = {
      outcome: "ok",
      error_code: null,
      model: "vision/model",
      source: "dedicated",
      latency_ms: 30,
      vision_verified: true,
    };
    replies["PUT /api/v1/owner/model3d-vision-route"] = new Response(null, { status: 204 });
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    let card = within(await screen.findByRole("form", { name: "Koneksi visi" }));
    const url = () => card.getByLabelText("URL router") as HTMLInputElement;
    const key = () => card.getByLabelText("Kunci API untuk URL ini") as HTMLInputElement;
    const model = () => card.getByLabelText("Model visi") as HTMLInputElement;
    expect(url().maxLength).toBe(200);
    expect(key().maxLength).toBe(3724);
    expect(key().type).toBe("password");
    expect(key().value).toBe("");
    expect(key().placeholder).toBe("••••••••");
    expect(key().required).toBe(false);
    expect(
      (card.getByRole("radio", { name: "Pakai router visi khusus" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(card.queryByText(/Perubahan belum disimpan/)).toBeNull();

    // The saved key is reused for the same address: neither request carries it.
    fireEvent.click(card.getByRole("button", { name: "Muat model" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/model3d-vision-route/models",
      body: { base_url: "https://vision.invalid/v1" },
    });
    expect(await card.findAllByText("2 model tersedia. Ketik untuk mencari atau isi manual.")).toHaveLength(2);
    fireEvent.click(card.getByRole("button", { name: "Tes model visi" }));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/model3d-vision-route/test",
      body: { base_url: "https://vision.invalid/v1", model: "vision/model" },
    });
    expect(await card.findByText("Terverifikasi dalam 30 ms: vision/model membaca gambar dengan benar.")).toBeTruthy();
    expect(writes().map((call) => call.method)).toEqual(["POST", "POST"]);

    // Any edit clears a test result and keeps the draft across settings tabs.
    fireEvent.change(model(), { target: { value: "vision/edited" } });
    expect(card.queryByText(/Terverifikasi dalam 30 ms/)).toBeNull();
    expect(card.getByText("Perubahan belum disimpan")).toBeTruthy();
    expect(screen.getByText("Koneksi AI belum disimpan. Simpan di kartunya.")).toBeTruthy();
    act(() => {
      window.location.hash = "#/pengaturan/intake";
    });
    await waitFor(() => expect(screen.queryByRole("form", { name: "Koneksi visi" })).toBeNull());
    act(() => {
      window.location.hash = "#/pengaturan/produksi";
    });
    card = within(await screen.findByRole("form", { name: "Koneksi visi" }));
    expect(model().value).toBe("vision/edited");
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    act(() => {
      window.location.hash = "#/jobs";
    });
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(window.location.hash).toBe("#/pengaturan/produksi");
    ask.mockRestore();

    // A new address needs its own key and clears the old model suggestions.
    fireEvent.change(key(), { target: { value: "typed-key" } });
    fireEvent.change(url(), { target: { value: "https://other.invalid/v1" } });
    expect(key().value).toBe("");
    expect(key().required).toBe(true);
    expect(card.queryByText("2 model tersedia. Ketik untuk mencari atau isi manual.")).toBeNull();

    // A failed model list still allows typing a model by hand.
    replies["POST /api/v1/owner/model3d-vision-route/models"] = {
      outcome: "failed",
      error_code: "vision.model_unavailable",
      models: [],
    };
    fireEvent.change(key(), { target: { value: "new-key" } });
    fireEvent.click(card.getByRole("button", { name: "Muat model" }));
    expect(await card.findByText(/Daftar model gagal dimuat \(vision.model_unavailable\)/)).toBeTruthy();
    expect(writes()[2]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/model3d-vision-route/models",
      body: { base_url: "https://other.invalid/v1", api_key: "new-key" },
    });
    fireEvent.change(model(), { target: { value: "vision/manual" } });
    replies["GET /api/v1/owner/model3d-vision-route"] = visionSettings({
      mode: "dedicated",
      dedicated: { base_url: "https://other.invalid/v1", model: "vision/manual", key_present: true },
      effective: {
        source: "dedicated",
        base_url: "https://other.invalid/v1",
        model: "vision/manual",
        key_present: true,
        fallback_count: 0,
      },
      status: "ready",
      error_code: null,
    });
    fireEvent.click(card.getByRole("button", { name: "Simpan koneksi" }));
    await waitFor(() => expect(writes()).toHaveLength(4));
    expect(writes()[3]).toMatchObject({
      method: "PUT",
      path: "/api/v1/owner/model3d-vision-route",
      body: { base_url: "https://other.invalid/v1", model: "vision/manual", api_key: "new-key" },
      csrf: "t-1",
    });
    expect(await card.findByText("Koneksi visi disimpan.")).toBeTruthy();
    await waitFor(() => expect(key().required).toBe(false));
    expect(key().value).toBe("");
    expect(JSON.stringify(window.localStorage)).not.toContain("new-key");
  });

  it("asks before deleting or inheriting over a saved vision route, and reports a refused save", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    replies["GET /api/v1/owner/model3d-vision-route"] = savedVision;
    replies["DELETE /api/v1/owner/model3d-vision-route"] = new Response(null, { status: 204 });
    replies["PUT /api/v1/owner/model3d-vision-route"] = json(
      { error: { code: "vision.key_missing", message: "Enter the key for this address" } },
      422,
    );
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    const card = within(await screen.findByRole("form", { name: "Koneksi visi" }));

    fireEvent.change(card.getByLabelText("Model visi"), { target: { value: "vision/draft" } });
    expect(card.getByText("Perubahan belum disimpan")).toBeTruthy();
    fireEvent.click(card.getByRole("button", { name: "Buang perubahan" }));
    expect((card.getByLabelText("Model visi") as HTMLInputElement).value).toBe("vision/model");
    expect(card.queryByText("Perubahan belum disimpan")).toBeNull();

    fireEvent.change(card.getByLabelText("Model visi"), { target: { value: "vision/changed" } });
    fireEvent.click(card.getByRole("button", { name: "Simpan koneksi" }));
    expect(await card.findByText("Kunci API untuk URL ini belum diisi.")).toBeTruthy();
    expect(card.getByText("vision.key_missing")).toBeTruthy();
    expect((card.getByLabelText("Model visi") as HTMLInputElement).value).toBe("vision/changed");
    expect(card.getByText("Perubahan belum disimpan")).toBeTruthy();
    fireEvent.click(card.getByRole("button", { name: "Buang perubahan" }));

    fireEvent.click(card.getByRole("button", { name: "Hapus koneksi visi khusus" }));
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText("Hapus koneksi visi khusus?")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Batal" }));
    expect(sent.some((call) => call.method === "DELETE")).toBe(false);

    fireEvent.click(card.getByRole("radio", { name: "Warisi router teks bersama" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Batal" }),
    );
    expect(
      (card.getByRole("radio", { name: "Pakai router visi khusus" }) as HTMLInputElement).checked,
    ).toBe(true);

    replies["GET /api/v1/owner/model3d-vision-route"] = visionSettings();
    fireEvent.click(card.getByRole("radio", { name: "Warisi router teks bersama" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Hapus dan pakai warisan" }),
    );
    await waitFor(() => expect(writes().some((call) => call.method === "DELETE")).toBe(true));
    expect(
      await card.findByText("Koneksi visi khusus dihapus. Visi memakai router teks bersama."),
    ).toBeTruthy();
    await waitFor(() => expect(card.queryByLabelText("URL router")).toBeNull());
    expect(
      (card.getByRole("radio", { name: "Warisi router teks bersama" }) as HTMLInputElement).checked,
    ).toBe(true);
  });

  it("starts a dedicated vision draft from inherit mode and validates before testing", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    const card = within(await screen.findByRole("form", { name: "Koneksi visi" }));
    expect(card.queryByLabelText("URL router")).toBeNull();
    fireEvent.click(card.getByRole("radio", { name: "Pakai router visi khusus" }));
    expect(card.getByLabelText("URL router")).toBeTruthy();
    expect((card.getByRole("button", { name: "Simpan koneksi" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
    fireEvent.click(card.getByRole("button", { name: "Tes model visi" }));
    expect(await card.findByText("Isi URL dan model visi dulu.")).toBeTruthy();
    expect(writes()).toEqual([]);

    // The server's model pattern is checked before saving or testing an invalid model id.
    fireEvent.change(card.getByLabelText("URL router"), {
      target: { value: "https://vision.invalid/v1" },
    });
    fireEvent.change(card.getByLabelText("Kunci API untuk URL ini"), {
      target: { value: "draft-key" },
    });
    fireEvent.change(card.getByLabelText("Model visi"), {
      target: { value: "bad model" },
    });
    fireEvent.click(card.getByRole("button", { name: "Tes model visi" }));
    expect(
      await card.findByText("Nama model visi tidak sesuai pola yang diizinkan."),
    ).toBeTruthy();
    fireEvent.click(card.getByRole("button", { name: "Simpan koneksi" }));
    expect(
      await card.findByText("Nama model visi tidak sesuai pola yang diizinkan."),
    ).toBeTruthy();
    expect(writes()).toEqual([]);
  });

  it("sends one vision request at a time", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    replies["GET /api/v1/owner/model3d-vision-route"] = savedVision;
    const answers: Array<() => void> = [];
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", (request: Request) => {
      if (new URL(request.url).pathname === "/api/v1/owner/model3d-vision-route/test") {
        return new Promise<Response>((resolve) => {
          answers.push(() =>
            resolve(
              json({
                outcome: "ok",
                error_code: null,
                model: "vision/model",
                source: "dedicated",
                latency_ms: 12,
                vision_verified: true,
              }),
            ),
          );
        });
      }
      return base(request);
    });
    window.location.hash = "#/pengaturan/produksi";
    render(<App />);
    const card = within(await screen.findByRole("form", { name: "Koneksi visi" }));
    const test = card.getByRole("button", { name: "Tes model visi" });
    fireEvent.click(test);
    fireEvent.click(test);
    await waitFor(() => expect(answers).toHaveLength(1));
    answers[0]();
    expect(await card.findByText(/Terverifikasi dalam 12 ms/)).toBeTruthy();
    fireEvent.click(test);
    await waitFor(() => expect(answers).toHaveLength(2));
    answers[1]();
  });

  it("keeps the vision connection owner-only and draws it in English", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.model3d.judge_model", "Visual: Model 3D"),
    ];
    replies["GET /api/v1/owner/model3d-vision-route"] = new Response(
      JSON.stringify({ error: { code: "auth.forbidden", message: "no" } }),
      { status: 403, headers: { "Content-Type": "application/json" } },
    );
    window.location.hash = "#/pengaturan/produksi";
    const first = render(<App />);
    expect(
      await screen.findByText("Hanya pemilik yang bisa melihat dan mengubah koneksi visi."),
    ).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Koneksi visi" })).toBeNull();
    expect(screen.queryByText("auth.forbidden")).toBeNull();
    first.unmount();
    cleanup();

    replies["GET /api/v1/owner/preferences"] = {
      locale: "en",
      default: "en",
      options: ["en", "id"],
      updated_at: null,
    };
    replies["GET /api/v1/owner/model3d-vision-route"] = savedVision;
    render(<App />);
    const card = within(await screen.findByRole("form", { name: "Vision connection" }));
    expect(
      screen.getByText("Model override for recipe authoring / inherited vision"),
    ).toBeTruthy();
    expect(card.getByRole("radio", { name: "Inherit the shared text router" })).toBeTruthy();
    expect(card.getByRole("radio", { name: "Use a dedicated vision router" })).toBeTruthy();
    expect(card.getByText("Dedicated vision router")).toBeTruthy();
    expect(card.getByText("Configured")).toBeTruthy();
    expect(card.getByRole("button", { name: "Load models" })).toBeTruthy();
    expect(card.getByRole("button", { name: "Test vision model" })).toBeTruthy();
    expect(card.getByRole("button", { name: "Save connection" })).toBeTruthy();
    expect(card.getByRole("button", { name: "Delete dedicated vision connection" })).toBeTruthy();
  });

  it("shows the old acquisition router only until the shared one is set", async () => {
    const key = { name: "visual.acquire_router_api_key", label: "Acquisition router API key", present: true, updated_at: NOW };
    replies["GET /api/v1/owner/managed-settings"] = [
      setting("visual.acquire.enabled", "Visual: Akuisisi"),
      setting("visual.acquire.router_base_url", "Visual: Akuisisi", "https://old.invalid/v1"),
    ];
    replies["GET /api/v1/owner/credentials"] = [key];
    window.location.hash = "#/pengaturan/ai";
    const { unmount } = render(<App />);
    expect(await screen.findByDisplayValue("https://old.invalid/v1")).toBeTruthy();
    expect(screen.getByRole("article", { name: key.label })).toBeTruthy();
    unmount();

    replies["GET /api/v1/owner/chat-routes"] = { routes: [{ base_url: "https://chat.invalid/v1", model: "main" }], legacy: null, max_routes: 3, url_limit: 200, key_limit: 8000, model_pattern: "^.+$" };
    render(<App />);
    expect(await screen.findByDisplayValue("https://chat.invalid/v1")).toBeTruthy();
    expect(await screen.findByLabelText(/Jalankan job akuisisi/)).toBeTruthy();
    expect(screen.queryByDisplayValue("https://old.invalid/v1")).toBeNull();
    expect(screen.queryByRole("article", { name: key.label })).toBeNull();
  });

  it("offers only valid voice values, each engine its own, and shows an invalid stored one", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      { ...setting("studio.tts.engine", "Studio: Produksi", "f5"), category: "suara" },
      { ...setting("studio.tts.model", "Studio: Produksi", "libra-1"), category: "suara" },
      { ...setting("studio.tts.voice", "Studio: Produksi"), category: "suara" },
    ];
    for (const key of ["engine", "model", "voice"]) {
      replies[`PUT /api/v1/owner/managed-settings/studio.tts.${key}`] = new Response(null, { status: 204 });
    }
    window.location.hash = "#/pengaturan/suara";
    render(<App />);

    // Legacy F5 remains visible as an invalid stored selection, with no synthesis controls.
    expect(await screen.findByText(/Mesin suara f5 tidak valid/)).toBeTruthy();
    expect(screen.queryByRole("spinbutton")).toBeNull();
    const model = await screen.findByRole("combobox", { name: /Model suara/ });
    expect(await within(model).findByRole("option", { name: "Tidak valid: libra-1, pilih ulang" })).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox", { name: /Mesin suara/ }), { target: { value: "libra" } });
    expect(within(model).getAllByRole("option").map((o) => o.textContent)).toContain("Libra-TTS");
    expect((screen.getByRole("combobox", { name: /Model suara/ }) as HTMLSelectElement).value).toBe("Libra-TTS");
    const voice = screen.getByRole("combobox", { name: /Suara Libra/ });
    expect(within(voice).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Nilai server: env-value",
      "nina",
      "sofia",
    ]);
    expect(screen.getByText(/Profil suara Libra belum lengkap/)).toBeTruthy();
    fireEvent.change(voice, { target: { value: "nina" } });
    expect(screen.queryByText(/belum lengkap/)).toBeNull();

    fireEvent.click(button("Simpan perubahan"));
    await waitFor(() => expect(writes()).toHaveLength(3));
    expect(writes().map((call) => [call.path.split(".").pop(), call.body])).toEqual([
      ["engine", { value: "libra" }],
      ["model", { value: "Libra-TTS" }],
      ["voice", { value: "nina" }],
    ]);
  });

  it("folds the advanced settings, finds a setting by its plain title, and keeps the old addresses", async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      { ...setting("studio.token.video_million", "Studio", "1.5"), category: "ai", title: "Batas token per video", unit: "juta token" },
      { ...setting("studio.session.limit_minutes", "Studio: Produksi"), category: "ai", level: "advanced", title: "Batas waktu menulis", help: "Sesi yang lebih lama dihentikan." },
    ];
    window.location.hash = "#/pengaturan/ai";
    render(<App />);
    const basic = await screen.findByRole("textbox", { name: /Batas token per video \(juta token\)/ });
    expect(basic.closest("details")).toBeNull();
    const advanced = screen.getByRole("textbox", { name: /Batas waktu menulis/ });
    expect(advanced.closest("details")?.querySelector("summary")?.textContent).toBe("Lanjutan (1)");

    // Searching reads every page, in the words of the title, and says when nothing matches.
    fireEvent.change(screen.getByRole("searchbox", { name: "Cari pengaturan" }), { target: { value: "dihentikan" } });
    expect(screen.getByRole("textbox", { name: /Batas waktu menulis/ })).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: /Batas token per video/ })).toBeNull();
    fireEvent.change(screen.getByRole("searchbox", { name: "Cari pengaturan" }), { target: { value: "zzz" } });
    expect(screen.getByText("Tidak ada pengaturan yang cocok. Coba kata lain.")).toBeTruthy();
  });

  it("opens the old addresses of the settings tabs on the page that holds them now", async () => {
    window.location.hash = "#/pengaturan/cadangan";
    render(<App />);
    expect(await screen.findByText("Uji password baru ke repository sebelum mengganti.")).toBeTruthy();
    const parts = within(screen.getByRole("navigation", { name: "Bagian Sistem" }));
    expect(parts.getByRole("link", { name: "Cadangan" }).getAttribute("aria-current")).toBe("page");
  });

  it("deletes a credential only after the owner confirms", async () => {
    replies["GET /api/v1/owner/credentials"] = [
      { name: "youtube.client_secret", label: "Client secret", present: true, updated_at: NOW },
    ];
    replies["DELETE /api/v1/owner/credentials/youtube.client_secret"] = new Response(null, {
      status: 204,
    });
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: /^Hapus Client secret/ }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain("tidak bisa dikembalikan");
    expect(writes()).toEqual([]);
    fireEvent.click(within(dialog).getByRole("button", { name: "Hapus" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ method: "DELETE" });
  });
});

/** A screen of this width, for the media queries the shell asks. */
function stubWidth(width: number) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.startsWith("(max-width") && width <= parseFloat(query.replace(/[^0-9.]/g, "")),
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

/** A device that is dark or light now and can change while the page is open. */
function stubDevice(dark: boolean) {
  const listeners = new Set<() => void>();
  const media = {
    matches: dark,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  };
  vi.stubGlobal("matchMedia", (query: string) =>
    query.includes("width") ? { ...media, matches: false } : media,
  );
  return (nowDark: boolean) =>
    act(() => {
      media.matches = nowDark;
      listeners.forEach((listener) => listener());
    });
}
const lightPage = () => document.documentElement.classList.contains("light");

describe("the account's frame and the search", () => {
  it("leaves hidden entries out of the menu but still finds them from the keyboard", async () => {
    replies["GET /api/v1/owner/shell"] = { theme: "light", sidebar: null, hidden_menu: ["audit"], hideable: ["jobs", "audit"] };
    replies["GET /api/v1/owner/studio/videos"] = { items: [], total: 0, page: 1 };
    replies["GET /api/v1/owner/inventory"] = new Response("{}", { status: 403 });
    replies["GET /api/v1/owner/visual-assets"] = { items: [], next_cursor: null };
    render(<App />);

    const menu = await screen.findByRole("navigation", { name: "Menu utama" });
    await waitFor(() => expect(within(menu).queryByRole("link", { name: "Log Audit" })).toBeNull());
    expect(within(menu).getByRole("link", { name: "Pengaturan" })).toBeTruthy();
    expect(lightPage()).toBe(true);

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const box = await screen.findByRole("searchbox", { name: /Cari menu/ });
    fireEvent.change(box, { target: { value: "Audit" } });
    expect(screen.getByRole("link", { name: /Log Audit/ }).getAttribute("href")).toBe("#/audit");
    // A source that refuses or is missing does not take the other results with it.
    replies["GET /api/v1/owner/studio/schedules"] = { items: [{ schedule_key: "audit-harian" }] };
    fireEvent.change(box, { target: { value: "audit-h" } });
    expect(await screen.findByRole("link", { name: /audit-harian/ })).toBeTruthy();
    fireEvent.submit(box.closest("form")!);
    await waitFor(() => expect(window.location.hash).toBe("#/pengaturan/publikasi"));
  });
});

describe("theme", () => {
  it("starts on the device's theme and switches with the button, remembering it", async () => {
    stubDevice(true);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Pakai tema siang" }));

    expect(lightPage()).toBe(true);
    expect(window.localStorage.getItem(THEME_KEY)).toBe("light");
    fireEvent.click(screen.getByRole("button", { name: "Pakai tema malam" }));
    expect(lightPage()).toBe(false);
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
  });

  it("follows the device while on auto, and stops following once a theme is chosen", async () => {
    const changeDevice = stubDevice(true);
    render(<App />);
    await screen.findByRole("button", { name: "Pakai tema siang" });

    changeDevice(false);
    expect(lightPage()).toBe(true);
    expect(screen.getByRole("button", { name: "Pakai tema malam" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Pakai tema malam" }));
    changeDevice(false);
    expect(lightPage()).toBe(false);
  });

  it("offers auto, light, and dark on the settings page", async () => {
    stubDevice(false);
    replies["GET /api/v1/owner/settings"] = {
      intake_workflow_key: null,
      storage_provider: "filesystem",
      max_artifact_bytes: 1000,
      session_seconds: 28800,
      heartbeat_interval_seconds: 10,
      lease_seconds: 60,
      max_executions: 3,
      timeouts_seconds: {},
    };
    window.location.hash = "#/pengaturan/lanjutan";
    render(<App />);
    const group = await screen.findByRole("group", { name: "Tema" });
    const choice = (name: string) => within(group).getByRole("button", { name });

    expect(choice("Otomatis").getAttribute("aria-pressed")).toBe("true");
    expect(lightPage()).toBe(true);
    fireEvent.click(choice("Malam"));
    expect(choice("Malam").getAttribute("aria-pressed")).toBe("true");
    expect(lightPage()).toBe(false);
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
    fireEvent.click(choice("Otomatis"));
    expect(lightPage()).toBe(true);
    expect(window.localStorage.getItem(THEME_KEY)).toBe("auto");
  });

  it("shows destinations by readiness and never shows a stored credential", async () => {
    replies["GET /api/v1/owner/settings"] = {
      intake_workflow_key: null,
      storage_provider: "filesystem",
      max_artifact_bytes: 1000,
      session_seconds: 28800,
      heartbeat_interval_seconds: 10,
      lease_seconds: 60,
      max_executions: 3,
      timeouts_seconds: {},
    };
    replies["GET /api/v1/owner/vault"] = { available: false };
    replies["GET /api/v1/owner/destinations"] = [
      {
        id: "youtube-science",
        platform: "youtube",
        brand_id: "science",
        label: "Science",
        enabled: true,
        auto_private: false,
        readiness: "credential_missing",
        credential_updated_at: null,
        defaults: {},
      },
    ];
    replies["PUT /api/v1/owner/destinations/youtube-science/credential"] = {
      id: "youtube-science",
      platform: "youtube",
      brand_id: "science",
      label: "Science",
      enabled: true,
      auto_private: false,
      readiness: "ready",
      credential_updated_at: NOW,
        defaults: {},
    };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    expect(await screen.findByText("Kredensial belum ada")).toBeTruthy();
    expect(screen.getByText(/Kunci enkripsi belum dipasang/)).toBeTruthy();
    fireEvent.click(button("Kelola youtube-science"));
    fireEvent.click(screen.getByRole("button", { name: "Isi kredensial youtube-science" }));
    const field = screen.getByLabelText("kredensial youtube-science") as HTMLInputElement;
    expect(field.type).toBe("password");
    fireEvent.change(field, { target: { value: "secret-token" } });
    fireEvent.click(screen.getByRole("button", { name: "Simpan" }));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "PUT",
      path: "/api/v1/owner/destinations/youtube-science/credential",
      body: { value: "secret-token" },
      csrf: "t-1",
    });
    expect(document.body.textContent).not.toContain("secret-token");
  });

  it("shows the copies of the restic password and records the owner's confirmation", async () => {
    replies["GET /api/v1/owner/settings"] = {
      intake_workflow_key: null,
      storage_provider: "filesystem",
      max_artifact_bytes: 1000,
      session_seconds: 28800,
      heartbeat_interval_seconds: 10,
      lease_seconds: 60,
      max_executions: 3,
      timeouts_seconds: {},
    };
    replies["GET /api/v1/owner/credentials"] = [
      {
        name: "backup.restic_password",
        label: "Restic repository password (backup)",
        present: true,
        updated_at: NOW,
        file_copy: "stale",
        outside_copy: "never",
      },
    ];
    replies["POST /api/v1/owner/credentials/backup.restic_password/confirm"] = new Response(null, {
      status: 204,
    });
    window.location.hash = "#/pengaturan/cadangan";
    render(<App />);

    expect(await screen.findByText("Kedaluwarsa: nilai berubah sesudahnya")).toBeTruthy();
    expect(screen.getByText("Belum")).toBeTruthy();
    expect(screen.getAllByText(/make restic-password/).length).toBeGreaterThan(0);
    fireEvent.click(
      screen.getByRole("button", { name: "Saya sudah menyimpan salinan di luar server" }),
    );

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "POST",
      path: "/api/v1/owner/credentials/backup.restic_password/confirm",
      csrf: "t-1",
    });
  });

  it("works when storage is blocked", async () => {
    stubDevice(true);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Pakai tema siang" }));

    expect(lightPage()).toBe(true);
  });

  it("reads only known themes", () => {
    window.localStorage.setItem(THEME_KEY, "sepia");
    expect(readTheme()).toBe("auto");
    window.localStorage.setItem(THEME_KEY, "light");
    expect(readTheme()).toBe("light");
  });

  // The script that runs before the first paint and the rule in the app must never disagree.
  it.each([null, "auto", "light", "dark", "sepia"])(
    "the head script and the app agree when the stored theme is %s",
    (stored) => {
      for (const dark of [true, false]) {
        const classes = new Set<string>();
        const run = new Function("localStorage", "matchMedia", "document", themeScript);
        run(
          { getItem: () => stored },
          () => ({ matches: dark }),
          { documentElement: { classList: { add: (name: string) => classes.add(name) } } },
        );
        const theme: Theme = stored === "light" || stored === "dark" ? stored : "auto";
        expect(classes.has("light"), `${stored}, device dark: ${dark}`).toBe(isLight(theme, dark));
      }
    },
  );

  it("the head script leaves the dark theme when storage or matchMedia is missing", () => {
    const classes = new Set<string>();
    const run = new Function("localStorage", "matchMedia", "document", themeScript);
    run(
      {
        getItem: () => {
          throw new Error("blocked");
        },
      },
      undefined,
      { documentElement: { classList: { add: (name: string) => classes.add(name) } } },
    );
    expect(classes.size).toBe(0);
  });
});

describe("formatting", () => {
  it("takes the first letters of the first and last word of a name", () => {
    expect(initials("Ada Owner")).toBe("AO");
    expect(initials("  ada   king  owner ")).toBe("AO");
    expect(initials("Pemilik")).toBe("P");
    expect(initials("élodie")).toBe("É");
    expect(initials("   ")).toBe("");
  });

  it("reduces a size to its aspect ratio", () => {
    expect(aspect(1080, 1920)).toBe("9:16");
    expect(aspect(1920, 1080)).toBe("16:9");
    expect(aspect(1366, 768)).toBe("1366 × 768");
    expect(aspect(null, null)).toBe("Mengikuti sumber");
  });

  it("names today and yesterday", () => {
    const now = new Date("2026-12-02T12:00:00");
    expect(recent("2026-12-02T09:42:00", now)).toMatch(/^Hari ini, 09:42/);
    expect(recent("2026-12-01T09:42:00", now)).toMatch(/^Kemarin, /);
    expect(recent(null, now)).toBe("Belum ada");
  });
});

describe("formatting for reading", () => {
  it("keeps a number and its unit together", () => {
    expect(size(12_500_000)).toBe("12,5\u00a0MB");
    expect(size(900)).toBe("900\u00a0B");
    const now = "2026-12-02T10:00:00Z";
    expect(age("2026-12-02T09:59:48Z", now)).toBe("12\u00a0dtk lalu");
    expect(age("2026-12-02T09:50:00Z", now)).toBe("10\u00a0mnt lalu");
    expect(age("2026-12-02T06:00:00Z", now)).toBe("4\u00a0jam lalu");
  });

  it("titles the tab with the page and the product", () => {
    expect(pageTitle("jobs")).toBe("Job · Video Engines");
    expect(pageTitle("qc")).toBe("QC & Persetujuan · Video Engines");
    expect(pageTitle("nowhere")).toBe("Video Engines");
  });
});

describe("the query of the address", () => {
  it("splits the path from the query", () => {
    const { path, query } = parseHash("#/jobs/abc?state=FAILED&before=a%2Fb");
    expect(path).toEqual(["jobs", "abc"]);
    expect(query.get("state")).toBe("FAILED");
    expect(query.get("before")).toBe("a/b");
    expect(parseHash("#/audit").query.toString()).toBe("");
    expect(parseHash("").path).toEqual([]);
  });

  it("reads the query and changes only the keys it is given", () => {
    window.location.hash = "#/jobs?state=FAILED";
    const { result } = renderHook(() => useHashQuery());
    expect(result.current[0].get("state")).toBe("FAILED");

    act(() => result.current[1]({ before: "cur 1" }));
    expect(window.location.hash).toBe("#/jobs?state=FAILED&before=cur+1");
    act(() => result.current[1]({ state: undefined }));
    expect(window.location.hash).toBe("#/jobs?before=cur+1");
    act(() => result.current[1]({ before: "" }));
    expect(window.location.hash).toBe("#/jobs");
  });
});

describe("buttons", () => {
  it("do not submit a form unless they say so", () => {
    render(
      <>
        <Button>Plain</Button>
        <Button type="submit">Send</Button>
        <Button asChild>
          <a href="#/x">Link</a>
        </Button>
      </>,
    );
    expect(button("Plain").getAttribute("type")).toBe("button");
    expect(button("Send").getAttribute("type")).toBe("submit");
    expect(screen.getByRole("link", { name: "Link" }).hasAttribute("type")).toBe(false);
  });
});

describe("navigation behaviour", () => {
  it("names the tab after the page, and marks a host that is not production", async () => {
    window.location.hash = "#/jobs";
    render(<App />);
    await screen.findByText("Semua job");
    // The mock session answers environment "dev", so the tab says which host this is (F03).
    // The title follows in an effect, which can run after the text is found.
    await vi.waitFor(() => expect(document.title).toBe("[DEV] Job · Video Engines"));
  });

  it("replaces #/tasks, which has no page, with the job list", async () => {
    window.location.hash = "#/tasks";
    const before = window.history.length;
    render(<App />);
    await waitFor(() => expect(window.location.hash).toBe("#/jobs"));
    expect(window.history.length).toBeLessThanOrEqual(before + 1);
  });

  it("keeps the status filter and the page cursor in the address", async () => {
    replies["GET /api/v1/owner/instances"] = { items: [job], next: "cursor-2" };
    window.location.hash = "#/jobs?state=FAILED&before=cursor-1";
    render(<App />);

    const filter = (await screen.findByLabelText("Status job")) as HTMLSelectElement;
    await waitFor(() => expect(urls.some((url) => url.includes("state=FAILED&before=cursor-1"))).toBe(true));
    expect(filter.value).toBe("FAILED");

    fireEvent.click(button("Lebih lama"));
    expect(window.location.hash).toBe("#/jobs?state=FAILED&before=cursor-2");
    fireEvent.change(filter, { target: { value: "SUCCEEDED" } });
    // A new filter starts again from the newest.
    expect(window.location.hash).toBe("#/jobs?state=SUCCEEDED");
  });

  it("leaves focus on a select that changed the page", async () => {
    const other = { ...job, id: "5".repeat(36), title: "Job dua" };
    replies["GET /api/v1/owner/instances"] = { items: [job, other], next: null };
    replies[`GET /api/v1/owner/instances/${other.id}`] = {
      instance: other,
      version_number: 1,
      tasks: [],
      can_cancel: true,
      server_time: NOW,
    };
    window.location.hash = "#/graph";
    render(<App />);

    const choice = (await screen.findByLabelText("Job")) as HTMLSelectElement;
    choice.focus();
    fireEvent.change(choice, { target: { value: other.id } });
    await waitFor(() => expect(window.location.hash).toBe(`#/graph/${other.id}`));
    await screen.findAllByText("Job dua");
    expect(document.activeElement).toBe(choice);
  });

  it("moves focus to the page after following a link", async () => {
    window.location.hash = "#/jobs";
    render(<App />);
    await screen.findByText("Semua job");
    act(() => {
      window.location.hash = "#/workers";
    });
    await waitFor(() => expect(document.activeElement?.tagName).toBe("MAIN"));
  });

  it("shows a short capability summary and leaves retired workers out", async () => {
    const worker = (name: string, state: string, online: boolean, capabilities: string[]) =>
      ({
        id: `${name}-id`,
        name,
        node_name: "dell-node",
        state,
        max_concurrency: 1,
        last_heartbeat_at: NOW,
        telemetry_at: NOW,
        online,
        active_attempts: 0,
        cpu_cores_total: 6,
        cpu_cores_free: 4,
        memory_mb_total: 31000,
        memory_mb_free: 20000,
        capabilities: capabilities.map((capability) => ({ capability, status: "validated" })),
      }) as Schemas["Worker"];
    replies["GET /api/v1/owner/workers"] = {
      items: [
        worker("dell-render", "ONLINE", true, [
          "media.render",
          "media.render.3d",
          "media.qc",
          "media.transcode",
          "media.render.animation.template.story-run.v1",
        ]),
        worker("dell-media", "DISABLED", false, ["media.transcode"]),
      ],
      server_time: NOW,
    };
    window.location.hash = "#/workers";
    render(<App />);

    // Status: a compact, human summary that cannot run into the heartbeat column.
    expect(
      await screen.findByText("5 kapabilitas: Render · Render 3D · QC · +2 lagi"),
    ).toBeTruthy();
    // A retired worker is not part of the inventory.
    expect(screen.queryByText("dell-media")).toBeNull();
    // Rincian keeps the exact codes for an operator who needs them.
    expect(
      screen.getByText("media.render.animation.template.story-run.v1"),
    ).toBeTruthy();
  });

  it("shows the header health as neutral while the summary loads", async () => {
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", (request: Request) =>
      request.url.endsWith("/owner/summary") ? new Promise<Response>(() => {}) : base(request),
    );
    render(<App />);

    const pill = (await screen.findByText("Memeriksa sistem")).closest("p");
    expect(pill?.className).toContain("text-muted-foreground");
    expect(pill?.className).not.toContain("text-warn");
  });
});

describe("unsaved settings", () => {
  const draft = async () => {
    replies["GET /api/v1/owner/managed-settings"] = [
      {
        key: "notify.telegram_chat_id",
        group: "Notifikasi",
        category: "notifikasi",
        level: "basic",
        title: "chat",
        help: "",
        unit: "",
        source: "ui",
        description: "chat",
        hint: "a value",
        stored: "100000",
        environment: "env-value",
        effective: "100000",
      },
    ];
    window.location.hash = "#/pengaturan/notifikasi";
    render(<App />);
    fireEvent.change(await screen.findByRole("textbox", { name: /Chat Telegram penerima/ }), {
      target: { value: "200000" },
    });
    await screen.findByText("1 perubahan belum disimpan");
  };

  it("asks before another page of the app is opened, and goes back when declined", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    await draft();
    act(() => {
      window.location.hash = "#/jobs";
    });
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(window.location.hash).toBe("#/pengaturan/notifikasi"));
    expect(screen.getByText("1 perubahan belum disimpan")).toBeTruthy();
  });

  it("lets the owner leave when confirmed, and does not ask between settings tabs", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    await draft();
    act(() => {
      window.location.hash = "#/pengaturan/publikasi";
    });
    await screen.findByText("Tujuan publikasi");
    expect(ask).not.toHaveBeenCalled();
    act(() => {
      window.location.hash = "#/jobs";
    });
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(window.location.hash).toBe("#/jobs"));
  });

  it("saves with Enter through the form, and names the discard button for what it does", async () => {
    replies["PUT /api/v1/owner/managed-settings/notify.telegram_chat_id"] = new Response(null, {
      status: 204,
    });
    await draft();
    expect(button("Buang perubahan")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Simpan perubahan" }).getAttribute("type")).toBe("submit");
    fireEvent.submit(document.getElementById("settings-form") as HTMLFormElement);
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { value: "200000" } });
  });
});

describe("confirming a decision", () => {
  const open = async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    replies["POST /api/v1/owner/approvals"] = { id: 2, created: true };
    window.location.hash = "#/qc";
    render(<App />);
    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });
    checkConfirmed();
  };

  it("names the destination and the title, says it is final, and sends nothing until confirmed", async () => {
    await open();
    fireEvent.click(button("Setujui Judul contoh"));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain("Judul contoh");
    expect(dialog.textContent).toContain("youtube");
    expect(dialog.textContent).toContain("final");
    expect(writes()).toEqual([]);

    fireEvent.click(within(dialog).getByRole("button", { name: "Batal" }));
    expect(writes()).toEqual([]);

    fireEvent.click(button("Setujui Judul contoh"));
    confirmDialog("Setujui");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { decision: "APPROVED", destination: "youtube" } });
  });

  it("asks again before a rejection", async () => {
    await open();
    fireEvent.click(button("Tolak Judul contoh"));
    expect(screen.getByRole("alertdialog").textContent).toContain("menolak");
    expect(writes()).toEqual([]);
    confirmDialog("Tolak");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { decision: "REJECTED" } });
  });

  it("links the disabled actions to the help text", async () => {
    await open();
    const help = document.getElementById(
      button("Setujui Judul contoh").getAttribute("aria-describedby")!.split(" ")[0],
    );
    expect(help?.textContent).toContain("Satu keputusan untuk satu tujuan");
  });

  it.each([
    ["public", "", "Publik: semua orang bisa menonton", "Setujui & terbitkan publik"],
    ["private", "", "Privat: hanya Anda", "Setujui & terbitkan privat"],
    ["unlisted", "", "Tidak terdaftar: hanya yang punya tautan", "Setujui & terbitkan tidak terdaftar"],
    ["private", "2027-01-09T19:00", "Privat sampai jadwal tayang, lalu publik", "Setujui & terbitkan"],
  ])("says who will see a %s YouTube video on and above the button (schedule %j)", async (privacy, at, text, label) => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/publication-plan"] = {
      ...manualPlan,
      mode: "planned",
      brand_id: "science",
      targets: [
        { platform: "youtube", destination_id: "youtube-science", label: "Kanal sains", readiness: "ready", state: "ready", privacy },
      ],
      approve: ["youtube-science"],
    };
    window.location.hash = "#/qc";
    render(<App />);
    await screen.findByText("Kanal sains");
    if (at) {
      fireEvent.change(screen.getByLabelText("Jadwal tayang (zona waktu browser ini)"), { target: { value: at } });
    }
    expect(await screen.findByText(new RegExp(text))).toBeTruthy();
    const publish = button(`${label} Judul contoh`);
    expect(publish.textContent).toBe(label);
    expect(publish.getAttribute("aria-describedby")).toContain("consent");
  });

  it("approves every planned target at once, for the bytes on screen", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/publication-plan"] = {
      ...manualPlan,
      mode: "planned",
      brand_id: "science",
      targets: [
        { platform: "youtube", destination_id: "youtube-science", label: "Kanal sains", readiness: "ready", state: "ready" },
        { platform: "tiktok", destination_id: null, label: null, readiness: null, state: "unsupported" },
      ],
      approve: ["youtube-science"],
    };
    replies["POST /api/v1/owner/publication-approvals"] = { publication_ids: [] };
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByText("Kanal sains");
    expect(screen.queryByLabelText("Tujuan publikasi")).toBeNull();
    fireEvent.click(button("Setujui & terbitkan Judul contoh"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      path: "/api/v1/owner/publication-approvals",
      body: { sha256: "a".repeat(64), destinations: ["youtube-science"], qc_override: false },
    });
  });

  it("cannot approve while the logo is still missing", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [{ ...review, protection: { state: "waiting_logo", source_artifact_id: review.artifact.id } }],
      next: null,
    };
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByRole("link", { name: "Unggah logo" });
    await screen.findByLabelText("Tujuan publikasi");
    expect((button("Setujui Judul contoh") as HTMLButtonElement).disabled).toBe(true);
  });

  it("saves the description footer against the version it was loaded from", async () => {
    replies["GET /api/v1/owner/publishing-footer"] = { ...emptyFooter, version: 3 };
    replies["PUT /api/v1/owner/publishing-footer"] = { ...emptyFooter, version: 4 };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Tambah tautan" }));
    fireEvent.change(screen.getByLabelText("Nama tautan 1"), { target: { value: "Situs" } });
    fireEvent.change(screen.getByLabelText("Alamat tautan 1"), {
      target: { value: "https://example.test" },
    });
    replies["GET /api/v1/owner/publishing-footer"] = { ...emptyFooter, version: 4 };
    fireEvent.click(button("Simpan footer"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      body: { expected_version: 3, links: [{ label: "Situs", url: "https://example.test" }] },
    });
    // The save is still confirmed after the new version was loaded.
    expect(await screen.findByText("Tersimpan.")).toBeTruthy();
  });

  it("retries a refused decision from the failure", async () => {
    await open();
    replies["POST /api/v1/owner/approvals"] = json(
      { error: { code: "approval.conflict", message: "Refused" } },
      409,
    );
    fireEvent.click(button("Tolak Judul contoh"));
    confirmDialog("Tolak");
    expect((await screen.findByRole("alert")).textContent).toContain("approval.conflict");
    fireEvent.click(button("Coba lagi"));
    await waitFor(() => expect(writes()).toHaveLength(2));
  });

  it("shows empty values as a dash and a publication error as an alert", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [
        {
          ...review,
          decisions: [
            { id: 1, destination: "youtube", decision: "APPROVED", qc_override: false, decided_by: "owner", reason: null, created_at: NOW },
          ],
          publications: [
            {
              id: "6".repeat(36),
              destination: "youtube",
              created_at: NOW,
              upload_state: "FAILED",
              error_code: "upload.rejected",
              thumbnail_state: null,
            },
          ],
        },
      ],
      next: null,
    };
    window.location.hash = "#/qc";
    render(<App />);

    const alert = await screen.findByText("upload.rejected", { selector: "code" });
    expect(alert.closest("p")?.getAttribute("role")).toBe("alert");
    expect(alert.getAttribute("translate")).toBe("no");
    const table = screen.getByRole("region", { name: "Keputusan untuk Judul contoh" });
    expect(within(table).getByText("–")).toBeTruthy();
  });

  it("announces a reload in words", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    window.location.hash = "#/qc";
    render(<App />);
    await screen.findByText("Tujuan publikasi");
    fireEvent.click(button("Muat ulang"));
    expect(await screen.findByText("Antrean dimuat ulang.")).toBeTruthy();
  });
});

describe("forms", () => {
  const hold = async () => {
    replies[`POST /api/v1/owner/tasks/${task.id}/retry`] = { state: "READY" };
    render(<App />);
    const trigger = await screen.findByRole("button", { name: "Ulangi task Transcode" });
    fireEvent.click(trigger);
    return trigger.getAttribute("aria-label") as string;
  };

  it("focuses the reason field on a pointer that can point, and returns focus to the button on Escape", async () => {
    const name = await hold();
    const field = screen.getByLabelText("Alasan untuk ulangi task Transcode");
    expect(document.activeElement).toBe(field);
    expect(field.getAttribute("autocomplete")).toBe("off");

    fireEvent.keyDown(field, { key: "Escape" });
    expect(document.activeElement).toBe(button(name));
  });

  it("does not raise the keyboard on a touch screen", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    await hold();
    expect(document.activeElement).not.toBe(screen.getByLabelText("Alasan untuk ulangi task Transcode"));
  });

  it("returns focus to the button after cancelling", async () => {
    const name = await hold();
    fireEvent.click(button("Tidak jadi"));
    expect(document.activeElement).toBe(button(name));
  });

  it("offers to send again after a refusal", async () => {
    await hold();
    replies[`POST /api/v1/owner/tasks/${task.id}/retry`] = json(
      { error: { code: "task.busy", message: "Busy" } },
      409,
    );
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi task Transcode"), {
      target: { value: "coba" },
    });
    fireEvent.click(button("Konfirmasi ulangi"));
    expect((await screen.findByRole("alert")).textContent).toContain("task.busy");
    replies[`POST /api/v1/owner/tasks/${task.id}/retry`] = { state: "READY" };
    fireEvent.click(button("Coba lagi"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("marks a code as not for translation", async () => {
    await hold();
    expect(screen.getByText("retry.exhausted").getAttribute("translate")).toBe("no");
  });

  it("turns automatic private upload on for a destination and says what it means", async () => {
    replies["GET /api/v1/owner/destinations"] = [
      { ...knownDestination("youtube-science", "science"), auto_private: true },
    ];
    replies["PATCH /api/v1/owner/destinations/youtube-science"] = {};
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Kelola youtube-science" }));
    expect(screen.getByRole("note").textContent).toContain("otomatis sebagai private");
    const toggle = screen.getByRole("button", {
      name: "Matikan unggah otomatis private youtube-science",
    });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(toggle);

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      method: "PATCH",
      path: "/api/v1/owner/destinations/youtube-science",
      body: { auto_private: false },
    });
  });

  it("shows a TikTok destination with the Zernio binding instead of a credential or defaults form", async () => {
    replies["GET /api/v1/owner/destinations"] = [
      {
        ...knownDestination("tiktok-science", "science"),
        platform: "tiktok",
        label: "TikTok Sains",
      },
    ];
    replies["GET /api/v1/owner/zernio/credential"] = { configured: true, updated_at: NOW };
    replies["GET /api/v1/owner/zernio/status"] = {
      key: { configured: true, updated_at: NOW },
      bindings: [
        {
          destination_id: "tiktok-science",
          brand_id: "science",
          profile_id: "prof-1",
          account_id: "acc-1",
          connection_id: "conn-1",
        },
      ],
      connection_cost: {},
      delivery_controls: {},
    };
    replies["GET /api/v1/owner/zernio/profiles/check"] = {
      key_configured: true,
      connection_valid: true,
      send_ready: true,
      profiles: [{ id: "prof-1", name: "Sains" }],
      accounts: [
        {
          id: "acc-1",
          profile_id: "prof-1",
          username: "sains.id",
          display_name: "Sains",
          connection_valid: true,
          send_ready: true,
          needs_reconnection: false,
          problems: [],
        },
      ],
      binding: { destination_id: "tiktok-science", profile_id: "prof-1", account_id: "acc-1" },
      binding_valid: true,
      binding_problems: [],
      problems: [],
      selection_required: false,
      connection_cost: {},
    };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Kelola tiktok-science" }));
    expect(await screen.findByText("TikTok — @sains.id")).toBeTruthy();
    const summary = screen.getByText("TikTok — @sains.id").closest(".basis-full") as HTMLElement;
    expect(within(summary).getByText("Terhubung")).toBeTruthy();
    expect(within(summary).getByText("Terkonfigurasi")).toBeTruthy();
    expect(within(summary).getByText("Siap publikasi")).toBeTruthy();
    expect(within(summary).getByText("Aktif")).toBeTruthy();
    expect(within(summary).getByRole("button", { name: "Periksa koneksi" })).toBeTruthy();
    expect(within(summary).getByRole("button", { name: "Kelola akun" })).toBeTruthy();
    // Connected is not the same as able to send: a used-up quota is never shown as ready.
    const check = replies["GET /api/v1/owner/zernio/profiles/check"] as Record<string, unknown>;
    replies["GET /api/v1/owner/zernio/profiles/check"] = {
      ...check,
      send_ready: false,
      problems: ["zernio.posting_limit_reached"],
    };
    fireEvent.click(within(summary).getByRole("button", { name: "Periksa koneksi" }));
    expect(await within(summary).findByText(/Kuota posting TikTok akun ini sedang habis/)).toBeTruthy();
    expect(within(summary).getByText("Terhubung")).toBeTruthy();
    expect(screen.queryByText("Siap publikasi")).toBeNull();
    // A failed recheck drops the earlier success.
    delete replies["GET /api/v1/owner/zernio/profiles/check"];
    fireEvent.click(within(summary).getByRole("button", { name: "Periksa koneksi" }));
    expect(await within(summary).findByRole("alert")).toBeTruthy();
    expect(within(summary).queryByText("Terhubung")).toBeNull();
    expect(within(summary).getAllByText("Pemeriksaan gagal")).toHaveLength(2);
    // The card keeps the header toggle and offers no credential form or YouTube defaults.
    expect(screen.getByRole("button", { name: "Nonaktifkan tiktok-science" })).toBeTruthy();
    expect(screen.queryByLabelText("kredensial tiktok-science")).toBeNull();
    expect(screen.queryByRole("button", { name: "Simpan default tiktok-science" })).toBeNull();
    expect(screen.queryByLabelText("Kategori tiktok-science")).toBeNull();
    // A stored binding never asks for the API key again.
    expect(screen.queryByText(/API key Zernio belum tersimpan/)).toBeNull();
  });

  it("asks to choose the TikTok account and sends no provider check when no binding is stored", async () => {
    replies["GET /api/v1/owner/destinations"] = [
      {
        ...knownDestination("tiktok-science", "science", "credential_missing"),
        platform: "tiktok",
        label: "TikTok Sains",
      },
    ];
    replies["GET /api/v1/owner/zernio/status"] = {
      key: { configured: true, updated_at: NOW },
      bindings: [],
      connection_cost: {},
      delivery_controls: {},
    };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Kelola tiktok-science" }));
    expect(await screen.findByText("Pilih akun TikTok dari Zernio")).toBeTruthy();
    const summary = screen.getByText("Pilih akun TikTok dari Zernio").closest(".basis-full") as HTMLElement;
    expect(within(summary).getByText("Belum diatur")).toBeTruthy();
    expect(within(summary).getByText("Belum dipilih")).toBeTruthy();
    expect(within(summary).getByText("Akun TikTok belum dipilih")).toBeTruthy();
    expect(within(summary).getByRole("button", { name: "Kelola akun" })).toBeTruthy();
    expect(sent.some((call) => call.path.endsWith("/zernio/profiles/check"))).toBe(false);
    // The shortcut lands on the select that stores the binding, without a reload.
    fireEvent.click(within(summary).getByRole("button", { name: "Kelola akun" }));
    expect(document.activeElement?.id).toBe("zernio-section");
  });

  it("switches the Zernio section to the TikTok destination whose card asked for it", async () => {
    replies["GET /api/v1/owner/destinations"] = [
      {
        ...knownDestination("tiktok-science", "science", "credential_missing"),
        platform: "tiktok",
        label: "TikTok Sains",
      },
    ];
    replies["GET /api/v1/owner/zernio/status"] = {
      key: { configured: true, updated_at: NOW },
      bindings: [],
      connection_cost: {},
      delivery_controls: {},
    };
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    // The second destination is added after the page loaded; both sections read the same list.
    await screen.findByRole("button", { name: "Kelola tiktok-science" });
    const added = {
      ...knownDestination("tiktok-story", "storytelling", "credential_missing"),
      platform: "tiktok",
      label: "TikTok Cerita",
    };
    replies["POST /api/v1/owner/destinations"] = added;
    replies["GET /api/v1/owner/destinations"] = [
      ...(replies["GET /api/v1/owner/destinations"] as unknown[]),
      added,
    ];
    // The form ignores a submit until its platform list has loaded.
    const form = screen.getByRole("form", { name: "Tambah tujuan", hidden: true });
    await waitFor(() => expect((within(form).getByLabelText("Platform") as HTMLSelectElement).disabled).toBe(false));
    fireEvent.submit(form);

    const button = await screen.findByRole("button", { name: "Kelola tiktok-story" });
    const card = button.closest("article") as HTMLElement;
    fireEvent.click(button);
    fireEvent.click(within(card).getByRole("button", { name: "Kelola akun" }));

    const select = screen.getByLabelText("Destinasi brand TikTok") as HTMLSelectElement;
    expect(select.value).toBe("tiktok-story");
    expect(document.activeElement?.id).toBe("zernio-section");
  });

  it("says that the defaults are saved, and that a destination was added", async () => {
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    replies["PATCH /api/v1/owner/destinations/youtube"] = {};
    replies["POST /api/v1/owner/destinations"] = {};
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Kelola youtube" }));
    fireEvent.click(button("Simpan default youtube"));
    expect(await screen.findByText("Tersimpan.")).toBeTruthy();

    fireEvent.click(screen.getByText("Tambah tujuan"));
    const form = screen.getByRole("form", { name: "Tambah tujuan" });
    expect(await within(form).findByRole("option", { name: "YouTube" })).toBeTruthy();
    expect(
      within(within(form).getByLabelText("Platform")).getAllByRole("option").map((o) => (o as HTMLOptionElement).value),
    ).toEqual(productionOptions.publishing_platforms);
    fireEvent.change(within(form).getByLabelText("ID"), { target: { value: "yt-two" } });
    fireEvent.change(within(form).getByLabelText("Nama tampilan"), { target: { value: "Dua" } });
    expect(within(form).getByLabelText("ID").getAttribute("spellcheck")).toBe("false");
    fireEvent.click(within(form).getByRole("button", { name: "Tambah" }));
    expect(await screen.findByText("Tujuan ditambahkan.")).toBeTruthy();
    // Nobody has to know what a brand is: left alone, the channel takes every preset.
    expect(writes().at(-1)).toMatchObject({
      path: "/api/v1/owner/destinations",
      body: { id: "yt-two", platform: "youtube", label: "Dua" },
    });
    expect(writes().at(-1)?.body).not.toHaveProperty("brand_id");
  });

  it("returns focus to the secret's button after cancelling, and hides the value from autofill", async () => {
    replies["GET /api/v1/owner/credentials"] = [
      { name: "youtube.client_secret", label: "Client secret", present: false, updated_at: null },
    ];
    window.location.hash = "#/pengaturan/publikasi";
    render(<App />);

    const open = await screen.findByRole("button", { name: /^Isi Client secret/ });
    fireEvent.click(open);
    const field = screen.getByLabelText(/Client secret/, { selector: "input" });
    expect(field.getAttribute("autocomplete")).toBe("new-password");
    fireEvent.click(button("Batal"));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Isi Client secret/ }));
  });

  it("shows the language from editorial and offers no field to change it", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [{ ...review, publish_metadata: { language: "id-ID", audio_language: "id" } }],
      next: null,
    };
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByText(/Bahasa ikut identitas video/)).toBeTruthy();
    expect(screen.getByText("id-ID")).toBeTruthy();
    expect(screen.queryByLabelText("Bahasa judul dan deskripsi")).toBeNull();
    expect(screen.queryByLabelText("Bahasa audio")).toBeNull();
  });
});

describe("ErrorBoundary", () => {
  it("keeps a throwing view from blanking its neighbours and recovers when the page changes", () => {
    const boom = (): never => {
      throw new Error("worker row is broken");
    };
    const Bad = () => boom();
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { rerender } = render(
      <>
        <p>Rest of the page</p>
        <ErrorBoundary resetKey="a">
          <Bad />
        </ErrorBoundary>
      </>,
    );
    expect(screen.getByText("Rest of the page")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("worker row is broken");
    rerender(
      <>
        <p>Rest of the page</p>
        <ErrorBoundary resetKey="b">
          <span>fine now</span>
        </ErrorBoundary>
      </>,
    );
    expect(screen.getByText("fine now")).toBeTruthy();
    quiet.mockRestore();
  });
});

describe("the audit feed", () => {
  it("names the subject and actor from the server, and exports the filter as CSV", async () => {
    replies["GET /api/v1/owner/audit"] = {
      items: [
        {
          id: 1,
          occurred_at: NOW,
          actor_type: "system",
          actor_id: "a2bf1ed7-e9c3-4d09-8819-18448f429ce1",
          actor_name: "lab validate every minute",
          action: "visual_asset.version.validated",
          entity_type: "visual_asset_version",
          entity_id: "cae83f4e-34fa-4ac7-9006-a44d3ead09e3",
          subject_label: "Lampion Kertas v2",
          subject_href: "#/visual-assets/assets/6f1c1f69-0000-0000-0000-000000000000",
          reason_code: null,
          reason: null,
          before: { status: "draft" },
          after: { status: "approved" },
          workflow_instance_id: null,
          package_id: null,
          title: null,
          node_id: null,
        },
      ],
      next: null,
    };
    window.location.hash = "#/audit";
    render(<App />);

    const subject = await screen.findByRole("link", { name: "Lampion Kertas v2" });
    expect(subject.getAttribute("href")).toBe("#/visual-assets/assets/6f1c1f69-0000-0000-0000-000000000000");
    expect(screen.getByText("Versi aset lolos validasi")).toBeTruthy();
    expect(screen.getByText("lab validate every minute")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Unduh CSV (filter ini)" }).getAttribute("href")).toBe(
      "/api/v1/owner/audit/export?",
    );
  });
});

describe("repeated audit events (A7 item 4)", () => {
  const base = {
    actor_type: "system",
    actor_id: "schedule-1",
    actor_name: "lab validate every minute",
    entity_type: "visual_asset_version",
    entity_id: "11111111-1111-1111-1111-111111111111",
    subject_label: "Lampion Kertas v2",
    subject_href: "#/visual-assets/assets/22222222-2222-2222-2222-222222222222",
    reason_code: null,
    reason: null,
    before: null,
    after: null,
    workflow_instance_id: null,
    package_id: null,
    title: null,
    node_id: null,
  };
  it("folds identical automatic events but keeps failed ones apart and the raw records reachable", async () => {
    replies["GET /api/v1/owner/audit"] = {
      items: [
        { ...base, id: 3, occurred_at: NOW, action: "visual_asset.version.validated" },
        { ...base, id: 2, occurred_at: NOW, action: "visual_asset.version.validated" },
        { ...base, id: 1, occurred_at: NOW, action: "visual_asset.version.validated", reason_code: "failed" },
      ],
      next: null,
    };
    window.location.hash = "#/audit";
    render(<App />);
    expect(await screen.findByText(/berulang 2 kali sejak/)).toBeTruthy();
    const rows = document.querySelectorAll("tbody tr");
    expect(rows).toHaveLength(2);
    expect(screen.getByText("Semua 2 catatan")).toBeTruthy();
  });
});

describe("Aksesibilitas", () => {
  // jsdom has no layout, so contrast and size are checked in a browser; names, roles, labels and
  // landmarks are checked here on every page the menu leads to.
  it.each([
    ["phone", "#/"],
    ["desktop", "#/"],
    ["desktop", "#/studio"],
    ["desktop", "#/studio/baru"],
    ["desktop", "#/studio?tab=produksi"],
    ["desktop", "#/kalender"],
    ["desktop", "#/visual-assets"],
    ["desktop", "#/pengaturan/produksi"],
    ["desktop", "#/pengaturan/lanjutan"],
    ["desktop", "#/qc"],
    ["desktop", "#/jobs"],
    ["desktop", "#/workers"],
    ["desktop", "#/audit"],
  ])("has no violation on a %s at %s", async (screenKind, hash) => {
    if (screenKind === "phone") stubWidth(390);
    replies["GET /api/v1/owner/audit"] = {
      items: [{
        id: 1, occurred_at: NOW, actor_type: "system", actor_id: "s", actor_name: "s", action: "visual_asset.version.validated",
        entity_type: "visual_asset_version", entity_id: "v", subject_label: "Lampion", subject_href: null, reason_code: null,
        reason: null, before: null, after: null, workflow_instance_id: null, package_id: null, title: null, node_id: null,
      }],
      next: null,
    };
    window.location.hash = hash;
    const { container } = render(<App />);
    await screen.findByRole("heading", { level: 1 });
    await waitFor(() => expect(container.querySelector("[aria-busy=true]")).toBeNull());
    const { violations } = await axe.run(document.body, {
      runOnly: ["wcag2a", "wcag2aa", "wcag21aa", "best-practice"],
      rules: { "color-contrast": { enabled: false } },
    });
    expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html.slice(0, 160)).join(" | ")}`)).toEqual([]);
  });
});
