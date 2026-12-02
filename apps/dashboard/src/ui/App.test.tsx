import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../api/client";
import { App } from "./App";
import { aspect, initials, recent } from "./format";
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
  title: "Judul contoh",
  width: 1080,
  height: 1920,
  duration_seconds: 120,
  qc_passed: true,
  qc: [],
  decisions: [],
  publications: [],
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

const knownDestination = (id: string, brand: string, readiness = "ready"): Schemas["DestinationOut"] => ({
  id,
  platform: "youtube",
  brand_id: brand,
  label: id,
  enabled: true,
  readiness: readiness as Schemas["DestinationOut"]["readiness"],
  credential_updated_at: readiness === "ready" ? NOW : null,
  defaults: {},
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  sent = [];
  replies = {
    "GET /api/v1/owner/session": { subject: "sub", display_name: "Operator", csrf_token: "t-1" },
    "GET /api/v1/owner/summary": summary,
    "GET /api/v1/owner/instances": { items: [job], next: null },
    "GET /api/v1/owner/tasks": { items: [task], next: null, server_time: NOW },
    "GET /api/v1/owner/reviews": { items: [], next: null },
    "GET /api/v1/owner/workers": { items: [], server_time: NOW },
    "GET /api/v1/owner/audit": { items: [], next: null },
    "GET /api/v1/owner/destinations": [],
    "GET /api/v1/owner/vault": { available: true },
    "GET /api/v1/owner/credentials": [],
    "GET /api/v1/owner/managed-settings": [],
    "GET /api/v1/owner/workflows": [],
  };
  detail([]);
  vi.stubGlobal("fetch", async (request: Request) => {
    const path = new URL(request.url).pathname;
    const text = await request.text();
    sent.push({
      method: request.method,
      path,
      body: text ? JSON.parse(text) : null,
      csrf: request.headers.get("x-csrf-token"),
    });
    const reply = replies[`${request.method} ${path}`];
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
  it("asks for a sign-in when there is no session", async () => {
    replies = {};
    render(<App />);

    const link = await screen.findByRole("link", { name: "Masuk" });
    expect(link.getAttribute("href")).toBe("/api/v1/owner/login");
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("shows the counts, the control plane health, and the active job", async () => {
    detail([{ ...task, state: "RUNNING", node_id: "render" }]);
    render(<App />);

    const numbers = await screen.findByRole("list", { name: "Ringkasan angka" });
    await waitFor(() => expect(within(numbers).getByText("3/4")).toBeTruthy());
    expect(screen.getByText("Control Plane sehat")).toBeTruthy();
    expect(await screen.findByText("9:16")).toBeTruthy();
    // A running task without a trustworthy percentage shows its phase and no bar.
    expect(screen.getByText("transcode")).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("says the control plane is unwell when the orchestrator is silent", async () => {
    replies["GET /api/v1/owner/summary"] = { ...summary, orchestrator_active: false };
    render(<App />);

    expect(await screen.findByText("Control Plane bermasalah")).toBeTruthy();
    expect(screen.getByText("Orchestrator diam")).toBeTruthy();
  });

  it("explains a HOLD and retries only after a reason, with the CSRF token", async () => {
    replies[`POST /api/v1/owner/tasks/${task.id}/retry`] = { state: "READY" };
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Ulangi task Transcode" }));
    expect(screen.getByText("Percobaan ulang habis")).toBeTruthy();
    expect(screen.getByText("retry.exhausted")).toBeTruthy();
    expect(writes()).toEqual([]);
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi task Transcode"), {
      target: { value: "disk dikosongkan" },
    });
    fireEvent.click(button("Konfirmasi ulangi"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ body: { reason: "disk dikosongkan" }, csrf: "t-1" });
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

  it("closes approval when quality control failed", async () => {
    replies["GET /api/v1/owner/reviews"] = {
      items: [{ ...review, qc_passed: false }],
      next: null,
    };
    replies["GET /api/v1/owner/destinations"] = [knownDestination("youtube", "science")];
    window.location.hash = "#/qc";
    render(<App />);

    await screen.findByRole("option", { name: "youtube (YouTube)" });
    fireEvent.change(await screen.findByLabelText("Tujuan publikasi"), {
      target: { value: "youtube" },
    });

    expect(button("Setujui")).toHaveProperty("disabled", true);
    expect(button("Tolak")).toHaveProperty("disabled", false);
    expect(button("Serahkan ke publikasi")).toHaveProperty("disabled", true);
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
    expect(button("Serahkan ke publikasi")).toHaveProperty("disabled", true);
    fireEvent.change(destination, { target: { value: "youtube" } });
    fireEvent.click(button("Serahkan ke publikasi"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({
      path: "/api/v1/owner/publications",
      body: { artifact_id: review.artifact.id, destination: "youtube" },
    });
  });
});

describe("destinations in a review", () => {
  it("offers only ready destinations of the package brand", async () => {
    replies["GET /api/v1/owner/reviews"] = { items: [review], next: null };
    replies["GET /api/v1/owner/destinations"] = [
      knownDestination("youtube-science", "science"),
      knownDestination("youtube-general", "storytelling"),
      knownDestination("tiktok-science", "science", "credential_missing"),
    ];
    window.location.hash = "#/qc";
    render(<App />);

    expect(await screen.findByRole("option", { name: "youtube-science (YouTube)" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "youtube-general (YouTube)" })).toBeNull();
    expect(screen.queryByRole("option", { name: "tiktok-science (YouTube)" })).toBeNull();
    expect(screen.getByText(/Brand paket: science/)).toBeTruthy();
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
    expect(screen.getByText(/ada di handoff\./)).toBeTruthy();
    expect(screen.getByText("Dari editorial: standard")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Tag (pisahkan dengan koma)"), {
      target: { value: "fraktal, matematika, fraktal" },
    });
    fireEvent.change(screen.getByLabelText("Boleh di-embed"), { target: { value: "tidak" } });
    fireEvent.change(screen.getByLabelText("Jadwal tayang (zona waktu browser ini)"), {
      target: { value: "2030-01-15T19:30" },
    });
    fireEvent.click(button("Serahkan ke publikasi"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    const body = writes()[0].body as { overrides: unknown; publish_at: string };
    expect(body.overrides).toEqual({ tags: ["fraktal", "matematika"], embeddable: false });
    expect(body.publish_at).toBe(new Date("2030-01-15T19:30").toISOString());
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
    fireEvent.click(button("Serahkan ke publikasi"));

    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({
      artifact_id: review.artifact.id,
      destination: "youtube",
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
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi upload youtube-science"), {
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
    fireEvent.change(screen.getByLabelText("Alasan untuk ulangi thumbnail youtube-science"), {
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

    expect(await screen.findByText(/Akun Google tersambung/)).toBeTruthy();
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

    const home = await screen.findByRole("link", { name: "Video Engines, ke Ringkasan" });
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
    const first = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Ciutkan sidebar" }));

    expect(shell(first.container).classList.contains("folded")).toBe(true);
    expect(window.localStorage.getItem("ve.sidebar")).toBe("folded");
    expect(screen.getByRole("button", { name: "Tampilkan menu" })).toBeTruthy();
    // A folded link keeps its name for screen readers.
    const menu = screen.getByRole("navigation", { name: "Menu utama" });
    expect(within(menu).getByRole("link", { name: "Task Graph" })).toBeTruthy();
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

describe("settings tabs", () => {
  const setting = (key: string, group: string, stored: string | null = null) => ({
    key,
    group,
    description: key,
    hint: "a value",
    stored,
    environment: "env-value",
    effective: stored ?? "env-value",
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
