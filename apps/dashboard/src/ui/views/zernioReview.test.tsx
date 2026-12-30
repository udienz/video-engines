import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../api/client";
import { setLocale } from "../preferences";
import { Output } from "./Review";

type Destination = Schemas["DestinationOut"];
type Review = Schemas["Review"];

let replies: Record<string, unknown> = {};
let sent: { method: string; path: string }[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const destinations = [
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
] as unknown as Destination[];

const manualPlan = {
  mode: "manual",
  approve: [],
  artifact_id: "art-1",
  brand_id: null,
  description: "",
  missing_channels: [],
  protected: true,
  sha256: "a".repeat(64),
  targets: [],
};

function makeItem(overrides: Record<string, unknown> = {}): Review {
  return {
    artifact: {
      id: "art-1",
      artifact_type: "video",
      created_at: "2026-12-30T00:00:00Z",
      media_type: "video/mp4",
      produced_by_task_id: null,
      sha256: "b".repeat(64),
      size_bytes: 2048,
      state: "ready",
    },
    brand_id: null,
    credits: [
      {
        author: "Fotografer A",
        license: "CC BY 4.0",
        provider: "Wikimedia",
        source_url: "https://example.test/foto",
      },
    ],
    decisions: [],
    duration_seconds: 30,
    has_thumbnail: false,
    height: 1920,
    package_id: null,
    package_revision: null,
    publications: [],
    publish_metadata: {},
    qc: [
      {
        checker: "media",
        checker_version: "1",
        created_at: "2026-12-30T00:00:00Z",
        findings: [],
        id: 1,
        report_artifact_id: "rep-1",
        verdict: "pass",
      },
    ],
    qc_passed: true,
    title: "Video Uji",
    width: 1080,
    workflow_instance_id: "00000000-0000-0000-0000-000000000001",
    workflow_key: "test",
    ...overrides,
  } as unknown as Review;
}

function publication(destination: string, upload_state: string, error_code?: string) {
  return {
    approval_id: 1,
    created_at: "2026-12-30T00:00:00Z",
    created_by: "owner",
    destination,
    id: `pub-${destination}-${upload_state}`,
    upload_state,
    error_code: error_code ?? null,
  };
}

beforeEach(() => {
  setLocale("id");
  sent = [];
  replies = {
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
    "GET /api/v1/owner/publication-plan": manualPlan,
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
});

describe("Review output (Z6)", () => {
  it("shows the final artifact and credits and needs a non-default confirmation that material changes clear", async () => {
    render(
      <Output item={makeItem()} destinations={destinations} chosen={false} done={() => {}} />,
    );

    const player = document.querySelector("video");
    expect(player?.getAttribute("aria-label")).toBe("Video Uji");
    expect(screen.getByText("Fotografer A")).toBeTruthy();
    expect(screen.getByText(/Zona waktu browser:/)).toBeTruthy();

    const destination = await screen.findByLabelText("Tujuan publikasi");
    fireEvent.change(destination, { target: { value: "dest-tt" } });

    const confirm = screen.getByLabelText(/Saya sudah memeriksa video final/) as HTMLInputElement;
    expect(confirm.checked).toBe(false);
    const approve = screen.getByRole("button", { name: "Setujui Video Uji" }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    expect(
      screen.getByText(
        "Konfirmasi ini tidak aktif secara bawaan dan dihapus setiap kali materi berubah.",
      ),
    ).toBeTruthy();

    fireEvent.click(confirm);
    expect(confirm.checked).toBe(true);
    expect(approve.disabled).toBe(false);

    fireEvent.change(screen.getByLabelText("Jadwal tayang (zona waktu browser ini)"), {
      target: { value: "2026-12-31T10:00" },
    });
    expect(confirm.checked).toBe(false);
    expect(approve.disabled).toBe(true);

    fireEvent.click(confirm);
    expect(approve.disabled).toBe(false);
    fireEvent.change(destination, { target: { value: "" } });
    expect(confirm.checked).toBe(false);
    expect(approve.disabled).toBe(true);
  });

  it("reports processing, quota-pending, uncertain, failed and published and disables resend while uncertain", async () => {
    const item = makeItem({
      publications: [
        publication("dest-processing", "PROCESSING"),
        publication("dest-quota", "RETRY_WAIT", "rate_limited"),
        publication("dest-uncertain", "UNCERTAIN"),
        publication("dest-failed", "FAILED", "provider_error"),
        publication("dest-published", "PUBLISHED"),
      ],
    });
    render(<Output item={item} destinations={destinations} chosen={false} done={() => {}} />);

    expect(screen.getByText("Sedang diproses.")).toBeTruthy();
    expect(
      screen.getByText(
        "Tertunda karena kuota; sistem menunggu jadwal berikutnya, tanpa kirim ulang manual.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("Hasil belum pasti; kirim ulang dinonaktifkan sampai hasil dikonfirmasi."),
    ).toBeTruthy();
    expect(screen.getByText("Gagal; periksa kode galat dan tindakan pemulihan.")).toBeTruthy();
    expect(screen.getByText("Terbit.")).toBeTruthy();
    expect(screen.getByText("Kirim ulang dinonaktifkan selama hasil belum pasti.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Kirim ulang/ })).toBeNull();
    // Only the failed publication offers a retry; the uncertain one does not.
    expect(screen.getAllByRole("button", { name: /Ulangi upload/ }).length).toBe(1);

    await screen.findByLabelText("Tujuan publikasi");
  });

  it("shows native TikTok as blocked without activation controls and renders Zernio provider data", async () => {
    const targetPlans = {
      "dest-zernio": {
        account_id: "acc-1",
        account_remote_id: "remote-1",
        ai_generated: true,
        artifact_id: "art-1",
        brand_organic: true,
        branded_content: false,
        caption: "Halo TikTok",
        destination_id: "dest-zernio",
        disable_comment: false,
        disable_duet: true,
        disable_stitch: false,
        document: {},
        issues: [],
        label: "Zernio Brand",
        mode: "public",
        platform: "tiktok",
        publish_at: null,
        snapshot_version: "snap-1",
        provider: "zernio",
        contract_version: "v1",
        audience: "PUBLIC_TO_EVERYONE",
        zernio_binding: {
          profile_id: "prof-1",
          account_id: "acc-1",
          connection_id: "conn-1",
          credential_name: "zernio-tiktok",
        },
        identity: {
          platform: "tiktok",
          profile_id: "prof-1",
          profile_name: "Brand Satu",
          timezone: "Asia/Jakarta",
          account_id: "acc-1",
          username: "brand_satu",
          display_name: "Brand Satu",
          connection_id: "conn-1",
          connection_status: "connected",
          account_status: "active",
        },
        capabilities: {
          supports_public: true,
          max_video_duration_sec: 180,
          privacy_levels: [],
          interaction_settings: {},
        },
        interactions: {
          allow_comment: true,
          allow_duet: false,
          allow_stitch: true,
          disable_comment: false,
          disable_duet: true,
          disable_stitch: false,
        },
        disclosure: { ai_generated: true, brand_organic: true, branded_content: false },
        cover: { thumbnail_offset_ms: 1500 },
      },
    };
    const planned = {
      ...manualPlan,
      mode: "planned",
      approve: ["dest-zernio"],
      targets: [
        {
          destination_id: "dest-native",
          platform: "tiktok",
          label: "Asli",
          state: "not_ready",
          readiness: "blocked",
          provider: "native",
          reason_code: "tiktok.native_disabled",
          reason: "TikTok native dinonaktifkan pemilik.",
          consequence: "Gunakan koneksi Zernio.",
        },
        {
          destination_id: "dest-zernio",
          platform: "tiktok",
          label: "Zernio Brand",
          state: "ready",
          readiness: "ready",
          provider: "zernio",
        },
      ],
      target_plans: targetPlans,
    };
    replies["GET /api/v1/owner/publication-plan"] = planned;
    replies["POST /api/v1/owner/publication-plan/preview"] = planned;

    render(
      <Output item={makeItem()} destinations={destinations} chosen={false} done={() => {}} />,
    );

    const native = await screen.findByRole("group", { name: "TikTok · Asli" });
    expect(within(native).getByRole("alert").textContent).toContain(
      "TikTok native dinonaktifkan sementara",
    );
    expect(within(native).getByText(/Tidak ada tombol aktivasi, tes, atau sambungkan ulang/)).toBeTruthy();
    expect(within(native).queryByRole("button")).toBeNull();

    const zernio = screen.getByRole("group", { name: "TikTok · Zernio Brand" });
    expect(within(zernio).getByText(/Penyedia: Zernio/)).toBeTruthy();
    expect(within(zernio).getByText(/Identitas akun:/)).toBeTruthy();
    expect(within(zernio).getByText(/Ikatan profil:/)).toBeTruthy();
    expect(within(zernio).getByText(/Audiens: Publik \(semua orang\)/)).toBeTruthy();
    expect(within(zernio).getByText(/Zona waktu jadwal: WIB/)).toBeTruthy();
    expect(within(zernio).getByText(/Sampul: 1500 ms/)).toBeTruthy();
    expect(within(zernio).getByText(/Interaksi:/)).toBeTruthy();
    expect(within(zernio).getByText(/Label AI: ya, buatan AI/)).toBeTruthy();
    expect(within(zernio).getByText(/Deklarasi komersial: brand organic/)).toBeTruthy();
    expect(within(zernio).getByText(/Durasi maksimum 180 detik/)).toBeTruthy();
    expect(within(zernio).queryByRole("button")).toBeNull();

    const approve = await screen.findByRole("button", { name: /Setujui 1 tujuan · TikTok publik/ });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    expect(sent.some((call) => call.method === "POST" && call.path.endsWith("/preview"))).toBe(true);

    fireEvent.click(screen.getByLabelText(/Saya sudah memeriksa video final/));
    expect((approve as HTMLButtonElement).disabled).toBe(false);
  });

  it("blocks sending with a public-only reason when the TikTok account lacks public posting", async () => {
    const issue = {
      code: "tiktok.permission_missing",
      field: "mode",
      message: "Akun TikTok tidak diizinkan mengirim posting publik",
      actual: "public",
      limit: [],
      action: "Periksa izin akun TikTok di Zernio.",
    };
    const targetPlans = {
      "dest-zernio": {
        account_id: "acc-1",
        account_remote_id: "remote-1",
        ai_generated: true,
        artifact_id: "art-1",
        brand_organic: true,
        branded_content: false,
        caption: "Halo TikTok",
        destination_id: "dest-zernio",
        disable_comment: false,
        disable_duet: true,
        disable_stitch: false,
        document: {},
        issues: [issue],
        label: "Zernio Brand",
        mode: "public",
        platform: "tiktok",
        publish_at: null,
        snapshot_version: "snap-1",
        provider: "zernio",
        contract_version: "v1",
        audience: "PUBLIC_TO_EVERYONE",
        zernio_binding: {
          profile_id: "prof-1",
          account_id: "acc-1",
          connection_id: "conn-1",
          credential_name: "zernio.api_key",
        },
        identity: {
          platform: "tiktok",
          profile_id: "prof-1",
          profile_name: "Brand Satu",
          timezone: "Asia/Jakarta",
          account_id: "acc-1",
          username: "brand_satu",
          display_name: "Brand Satu",
          connection_id: "conn-1",
          connection_status: "connected",
          account_status: "active",
        },
        capabilities: {
          supports_public: false,
          max_video_duration_sec: 180,
          privacy_levels: [],
          interaction_settings: {},
        },
        interactions: {
          allow_comment: true,
          allow_duet: false,
          allow_stitch: true,
          disable_comment: false,
          disable_duet: true,
          disable_stitch: false,
        },
        disclosure: { ai_generated: true, brand_organic: true, branded_content: false },
        cover: { thumbnail_offset_ms: 1500 },
      },
    };
    const planned = {
      ...manualPlan,
      mode: "planned",
      approve: ["dest-zernio"],
      targets: [
        {
          destination_id: "dest-zernio",
          platform: "tiktok",
          label: "Zernio Brand",
          state: "ready",
          readiness: "ready",
          provider: "zernio",
        },
      ],
      target_plans: targetPlans,
    };
    replies["GET /api/v1/owner/publication-plan"] = planned;
    replies["POST /api/v1/owner/publication-plan/preview"] = planned;

    render(
      <Output item={makeItem()} destinations={destinations} chosen={false} done={() => {}} />,
    );

    const zernio = await screen.findByRole("group", { name: "TikTok · Zernio Brand" });
    const restriction = within(zernio).getByText(/Pembatasan akun:/);
    expect(restriction.getAttribute("role")).toBe("alert");
    expect(restriction.textContent).toContain("Akun ini tidak mendukung posting publik");
    expect(restriction.textContent).toContain(
      "Pengiriman Zernio hanya mendukung posting publik dan diblokir sampai akun mendukungnya",
    );
    expect(within(zernio).getByText(/tidak diizinkan mengirim posting publik/)).toBeTruthy();
    expect(within(zernio).queryByText(/hanya draft/i)).toBeNull();
    expect(within(zernio).queryByRole("option", { name: /draft/i })).toBeNull();

    fireEvent.click(screen.getByLabelText(/Saya sudah memeriksa video final/));
    const approve = await screen.findByRole("button", { name: /TikTok publik/ });
    expect((approve as HTMLButtonElement).disabled).toBe(true);

    cleanup();
    setLocale("en");
    render(
      <Output item={makeItem()} destinations={destinations} chosen={false} done={() => {}} />,
    );
    const english = await screen.findByRole("group", { name: "TikTok · Zernio Brand" });
    const englishRestriction = within(english).getByText(/Account restrictions:/);
    expect(englishRestriction.textContent).toContain(
      "This account does not support public posts. Zernio sending supports public posts only and is blocked until the account supports them.",
    );
    expect(within(english).queryByText(/draft only/i)).toBeNull();
  });

  it("offers EN copy for the confirmation and uncertain status", async () => {
    setLocale("en");
    replies["GET /api/v1/owner/publication-plan"] = manualPlan;
    render(
      <Output
        item={makeItem({ publications: [publication("dest-uncertain", "UNCERTAIN")] })}
        destinations={destinations}
        chosen={false}
        done={() => {}}
      />,
    );
    expect(
      screen.getByText("This confirmation is off by default and is cleared whenever the material changes."),
    ).toBeTruthy();
    expect(
      screen.getByText("The result is uncertain; resend is disabled until it is confirmed."),
    ).toBeTruthy();
    expect(
      screen.getByText("Resend is disabled while the result is uncertain."),
    ).toBeTruthy();
    expect(await screen.findByLabelText("Publishing targets")).toBeTruthy();
  });
});
