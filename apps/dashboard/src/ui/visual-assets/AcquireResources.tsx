import { useCallback, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "../../api/client";
import { useHashQuery } from "../hooks";
import { translate } from "../i18n";
import { Code, Failure, Loaded, Panel } from "../parts";
import { when } from "../format";
import { useAct } from "../useAct";
import { useOnce, type Acquisition, type AcquisitionEvent, type AcquisitionOptions } from "./api";
import { Facts, Refresh, VaBadge } from "./parts";
import { jobStatusLabel, jobTone } from "./api";

/** The plan keys in the order a person reads them; every bound comes from the server. */
const PLAN_KEYS = [
  "max_tokens",
  "max_turns",
  "max_documents",
  "max_download_bytes",
  "max_active_seconds",
] as const;

type Plan = Record<string, number>;

function planDefaults(options: AcquisitionOptions): Plan {
  const limits = options.limits as Record<string, number>;
  const plan: Plan = {};
  for (const key of PLAN_KEYS) plan[key] = Number(limits[key] ?? 0);
  return plan;
}

function boundsOf(options: AcquisitionOptions, key: string): { min?: number; max?: number } {
  const row = (options.bounds[key] ?? {}) as { min?: number; max?: number };
  return { min: row.min ?? undefined, max: row.max ?? undefined };
}

function statusTone(status: string) {
  return jobTone(status);
}

/** Create one acquisition from a URL and a brief, with the server's own plan defaults. */
function AcquireForm({
  options,
  demands,
  onStarted,
}: {
  options: AcquisitionOptions;
  demands: { id: string; title?: string; state?: string }[];
  onStarted: (job: Acquisition) => void;
}) {
  const ids = {
    url: useId(),
    brief: useId(),
    demand: useId(),
  };
  const [url, setUrl] = useState("");
  const [brief, setBrief] = useState("");
  const [demandId, setDemandId] = useState("");
  const [plan, setPlan] = useState<Plan>(() => planDefaults(options));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();

  async function submit() {
    setError(undefined);
    if (!url.trim().startsWith("https://")) {
      setError(new Error(translate("URL harus diawali https://")));
      return;
    }
    if (!brief.trim()) {
      setError(new Error(translate("Isi ringkasan kebutuhan aset.")));
      return;
    }
    for (const key of PLAN_KEYS) {
      const { min, max } = boundsOf(options, key);
      const value = plan[key];
      if (!Number.isFinite(value) || (min !== undefined && value < min) || (max !== undefined && value > max)) {
        setError(
          new Error(
            translate("{key} di luar batas server ({min}–{max}).", {
              key,
              min: min ?? "?",
              max: max ?? "?",
            }),
          ),
        );
        return;
      }
    }
    setBusy(true);
    try {
      const job = await unwrap(
        api.POST("/v1/owner/visual-assets/acquisitions", {
          params: { header: { "Idempotency-Key": crypto.randomUUID() } },
          body: {
            url: url.trim(),
            brief: brief.trim(),
            demand_id: demandId || null,
            limits: plan,
          } as never,
        }),
      );
      onStarted(job as Acquisition);
      setUrl("");
      setBrief("");
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="va-form"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <label className="wide">
        <span>{translate("URL sumber (HTTPS)")}</span>
        <Input
          id={ids.url}
          type="url"
          inputMode="url"
          placeholder="https://github.com/… atau https://…/halaman atau arsip"
          value={url}
          maxLength={2048}
          onChange={(event) => setUrl(event.target.value)}
        />
      </label>
      <label className="wide">
        <span>{translate("Ringkasan kebutuhan aset")}</span>
        <Textarea
          id={ids.brief}
          rows={3}
          value={brief}
          maxLength={4000}
          onChange={(event) => setBrief(event.target.value)}
        />
      </label>
      <label>
        <span>{translate("Permintaan aset (opsional)")}</span>
        <NativeSelect id={ids.demand} value={demandId} onChange={(event) => setDemandId(event.target.value)}>
          <option value="">{translate("Tanpa permintaan")}</option>
          {demands.map((demand) => (
            <option key={demand.id} value={demand.id}>
              {demand.title ?? demand.id.slice(0, 8)} ({demand.state ?? "?"})
            </option>
          ))}
        </NativeSelect>
      </label>
      {PLAN_KEYS.map((key) => {
        const bounds = boundsOf(options, key);
        return (
          <label key={key}>
            <span>
              {key} ({bounds.min}–{bounds.max})
            </span>
            <Input
              type="number"
              min={bounds.min}
              max={bounds.max}
              value={String(plan[key] ?? "")}
              onChange={(event) =>
                setPlan((current) => ({ ...current, [key]: Number(event.target.value) }))
              }
            />
          </label>
        );
      })}
      <div className="wide actions">
        <Button type="submit" disabled={busy}>
          {busy ? translate("Mengantrekan…") : translate("Mulai akuisisi")}
        </Button>
        <span className="muted">
          {translate("Rencana memakai bawaan server; batasnya tidak bisa dilewati dari sini.")}
        </span>
      </div>
      {error && <Failure error={error} onRetry={() => void submit()} />}
    </form>
  );
}

function BudgetFacts({ job }: { job: Acquisition }) {
  const budget = job.budget as Record<string, unknown>;
  const limits = job.limits as Record<string, unknown>;
  const used = Number(budget.tokens_used ?? 0);
  const max = Number(limits.max_tokens ?? budget.max_tokens ?? 0);
  return (
    <Facts
      rows={[
        ["token", `${used} / ${max}${budget.tokens_estimated ? " (perkiraan)" : ""}`],
        ["giliran", `${String(budget.turns ?? 0)} / ${String(limits.max_turns ?? "?")}`],
        ["langkah", String(job.step ?? "-")],
        ["dibuat", when(job.created_at)],
      ]}
    />
  );
}

function Candidates({ job }: { job: Acquisition }) {
  const discovery = (job.discovery ?? undefined) as
    | {
        source?: Record<string, unknown>;
        candidates?: Record<string, unknown>[];
        licenses?: Record<string, unknown>[];
        dependencies?: Record<string, unknown>[];
        refusals?: Record<string, unknown>[];
      }
    | undefined;
  if (!discovery) return null;
  const source = discovery.source ?? {};
  return (
    <div className="grid gap-2">
      <Facts
        rows={[
          ["sumber", <Code key="u">{String(source.url ?? "-")}</Code>],
          ["jenis", String(source.kind ?? "-")],
          ["ref", String(source.ref ?? "-")],
          ["sha256", <Code key="s">{String(source.sha256 ?? "-").slice(0, 16)}</Code>],
          ["etag", String(source.etag ?? "-")],
          [
            "lisensi",
            (discovery.licenses ?? []).map((entry) => String(entry.id)).join(", ") ||
              translate("tidak terbaca"),
          ],
        ]}
      />
      {(discovery.candidates ?? []).length > 0 && (
        <ul className="va-checks">
          {(discovery.candidates ?? []).map((candidate, index) => (
            <li key={`${String(candidate.source_id ?? index)}`} className="plain">
              <Code>{String(candidate.source_id ?? "")}</Code> {String(candidate.path ?? candidate.url ?? "")}{" "}
              <span className="muted">
                {String(candidate.kind ?? "")}
                {candidate.format ? ` · ${String(candidate.format)}` : ""}
                {candidate.license_id ? ` · ${String(candidate.license_id)}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
      {(discovery.refusals ?? []).length > 0 && (
        <ul className="va-checks">
          {(discovery.refusals ?? []).map((refusal, index) => (
            <li key={`r-${index}`} className="warn">
              <strong>{String(refusal.code ?? "")}</strong> {String(refusal.path ?? "")}
            </li>
          ))}
        </ul>
      )}
      {(discovery.dependencies ?? []).length > 0 && (
        <p className="muted">
          {translate("{count} dependensi tercatat.", { count: (discovery.dependencies ?? []).length })}
        </p>
      )}
    </div>
  );
}

function AcquireDetail({ job, changed }: { job: Acquisition; changed: () => void }) {
  const { busy, error, run } = useAct(changed);
  const events = useOnce(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/visual-assets/acquisitions/{job_id}/events", {
            params: { path: { job_id: job.id } },
          }),
        ) as Promise<AcquisitionEvent[]>,
      [job.id],
    ),
  );
  const candidate = job.candidate as Record<string, unknown> | null | undefined;
  const proposal = job.proposal as Record<string, unknown> | null | undefined;
  const detailError = job.error as Record<string, unknown> | null | undefined;
  // A refused source keeps its reason inside `detail`.
  const errorDetail = (detailError?.detail ?? {}) as Record<string, unknown>;
  const actions = job.allowed_actions ?? [];
  const versionId = candidate ? String(candidate.version_id ?? "") : "";
  const assetId = candidate ? String(candidate.asset_id ?? "") : "";
  return (
    <div className="grid gap-2">
      <div className="actions">
        <VaBadge label={jobStatusLabel(job.status)} tone={statusTone(job.status)} />
        {job.reason && <Code>{job.reason}</Code>}
        <span className="spacer" />
        {actions.includes("pause") && (
          <Button variant="outline" disabled={busy} onClick={() => void run(() => unwrap(api.POST("/v1/owner/visual-assets/acquisitions/{job_id}/pause", { params: { path: { job_id: job.id } } })))}>
            {translate("Jeda")}
          </Button>
        )}
        {actions.includes("resume") && (
          <Button variant="outline" disabled={busy} onClick={() => void run(() => unwrap(api.POST("/v1/owner/visual-assets/acquisitions/{job_id}/resume", { params: { path: { job_id: job.id } } })))}>
            {translate("Lanjutkan")}
          </Button>
        )}
        {actions.includes("retry") && (
          <Button variant="outline" disabled={busy} onClick={() => void run(() => unwrap(api.POST("/v1/owner/visual-assets/acquisitions/{job_id}/retry", { params: { path: { job_id: job.id } } })))}>
            {translate("Ulangi")}
          </Button>
        )}
        {actions.includes("cancel") && (
          <Button
            variant="outline"
            disabled={busy}
            onClick={() =>
              void run(() =>
                unwrap(
                  api.POST("/v1/owner/visual-assets/acquisitions/{job_id}/cancel", {
                    params: { path: { job_id: job.id } },
                    body: { reason: translate("Dibatalkan pemilik") },
                  }),
                ),
              )
            }
          >
            {translate("Batalkan")}
          </Button>
        )}
        <Refresh onRefresh={changed} />
      </div>
      {error && <Failure error={error} onRetry={changed} />}
      <Facts
        rows={[
          ["url", <Code key="url">{job.url}</Code>],
          ["ringkasan", job.brief],
        ]}
      />
      <BudgetFacts job={job} />
      {detailError && (
        <div className="failure" role="alert">
          <strong>{String(detailError.code ?? "")}</strong>{" "}
          {String(detailError.message ?? errorDetail.message ?? "")}
          {!!errorDetail.next_action && <p>{String(errorDetail.next_action)}</p>}
        </div>
      )}
      {proposal && (
        <div className="va-checks">
          <p className="warn">
            <strong>{String(proposal.code ?? "")}</strong> {String(proposal.message ?? "")}
          </p>
          <p className="muted">{String(proposal.next_action ?? "")}</p>
        </div>
      )}
      {candidate && (
        <Facts
          rows={[
            ["hasil", String(candidate.kind ?? "-")],
            ["sha256", <Code key="sha">{String(candidate.sha256 ?? "-").slice(0, 16)}</Code>],
            ["lisensi", String(candidate.license_id ?? "-")],
            ["format", String(candidate.format ?? "-")],
          ]}
        />
      )}
      {assetId && (
        <p>
          <a href={`#/visual-assets/assets/${assetId}`}>
            {translate("Buka aset untuk pratinjau dan persetujuan")}
          </a>
          {versionId ? ` · ${translate("versi")} ${versionId.slice(0, 8)}` : ""}
        </p>
      )}
      <Candidates job={job} />
      <details>
        <summary>{translate("Peristiwa")}</summary>
        <Loaded resource={events} what={translate("peristiwa akuisisi")}>
          {(list) => (
            <ul className="va-checks">
              {list.map((event, index) => (
                <li key={`${event.action}-${index}`}>
                  <strong>{event.action}</strong> {when(event.at)}
                  {event.reason ? ` · ${event.reason}` : ""}
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </details>
    </div>
  );
}

export function AcquireResources() {
  const [query, setQuery] = useHashQuery();
  const selectedId = query.get("acquisition") ?? undefined;
  const [started, setStarted] = useState<Acquisition>();
  const options = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/acquisitions/options")) as Promise<AcquisitionOptions>, []),
  );
  const demands = useOnce(
    useCallback(() => unwrap(api.GET("/v1/owner/visual-assets/demands", { params: { query: { state: "open" } } })), []),
  );
  const history = useOnce(
    useCallback(
      () => unwrap(api.GET("/v1/owner/visual-assets/acquisitions", { params: { query: { limit: 25 } } })) as Promise<{ items: Acquisition[] }>,
      [],
    ),
  );
  const job = useOnce(
    useCallback(
      () =>
        selectedId
          ? (unwrap(api.GET("/v1/owner/visual-assets/acquisitions/{job_id}", { params: { path: { job_id: selectedId } } })) as Promise<Acquisition>)
          : Promise.resolve(undefined),
      [selectedId],
    ),
  );
  const shown = job.data ?? started;
  const changed = () => {
    job.reload();
    history.reload();
  };
  const demandItems = ((demands.data as { items?: { id: string; title?: string; state?: string }[] } | undefined)?.items ?? []);

  return (
    <div className="grid gap-3">
      <Panel
        icon="plus"
        title={translate("Ambil sumber")}
        note={translate(
          "Satu URL dan satu ringkasan kebutuhan. Server menemukan kandidat, membaca lisensinya, lalu mengadaptasi pilihan menjadi aset atau gaya berversi.",
        )}
      >
        <Loaded resource={options} what={translate("kontrak rencana")}>
          {(contract) => (
            <AcquireForm
              options={contract}
              demands={demandItems}
              onStarted={(next) => {
                setStarted(next);
                setQuery({ acquisition: next.id });
                history.reload();
              }}
            />
          )}
        </Loaded>
      </Panel>

      {shown && (
        <Panel
          icon="list"
          title={translate("Progres akuisisi")}
          note={translate("Langkah, anggaran, kandidat, dan lisensi dari job yang dipilih.")}
        >
          <AcquireDetail job={shown} changed={changed} />
        </Panel>
      )}

      <Panel
        icon="clock"
        title={translate("Riwayat akuisisi")}
        note={translate("Akuisisi terakhir beserta keadaannya.")}
      >
        <Loaded resource={history} what={translate("riwayat akuisisi")}>
          {(page) =>
            page.items.length === 0 ? (
              <p className="empty">{translate("Belum ada akuisisi.")}</p>
            ) : (
              <ul className="va-list">
                {page.items.map((item) => (
                  <li key={item.id} className="va-row">
                    <strong>{item.url}</strong>
                    <VaBadge label={jobStatusLabel(item.status)} tone={statusTone(item.status)} />
                    <span className="muted">
                      {item.reason ?? item.step ?? ""} · {when(item.created_at)}
                    </span>
                    <span className="spacer" />
                    <Button variant="outline" type="button" onClick={() => setQuery({ acquisition: item.id })}>
                      {translate("Lihat")}
                    </Button>
                  </li>
                ))}
              </ul>
            )
          }
        </Loaded>
      </Panel>
    </div>
  );
}
