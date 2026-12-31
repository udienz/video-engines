import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { count, dollars, elapsed, millionTokens, rupiah } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { DataTable } from "../DataTable";
import { Loaded } from "../parts";
import { kindLabel } from "../studioLabels";

/** Fixed decimals, so amounts sort by size: dollars first, then the estimate. */
const sortable = (row: { usd: number; estimated_idr: number | null }) =>
  (row.usd + (row.estimated_idr ?? 0) / 1e9).toFixed(9);

const amount = (value: number, unit: "usd" | "tokens") => (unit === "usd" ? dollars(value) : millionTokens(value));

/** Dollars the provider reported, and the estimate for sessions it gave no price for. */
const spent = (day: { usd: number; estimated_idr: number | null }) =>
  [
    day.usd > 0 || !day.estimated_idr ? dollars(day.usd) : "",
    day.estimated_idr ? translate("perkiraan {amount}", { amount: rupiah(day.estimated_idr) }) : "",
  ]
    .filter(Boolean)
    .join(" + ");

/** What a limit covers: the whole day, one preset, or one Video (with a link to it). */
function scopeName(scope: string) {
  const [what, name = ""] = scope.split(/:(.*)/);
  if (what === "video") return <a href={`#/studio/${encodeURIComponent(name)}`}>{name}</a>;
  return what === "preset" ? translate("Format {name}, hari ini", { name }) : translate("Semua task AI hari ini (UTC)");
}

/** Today's AI spend against the limits, the last days, and today's spend per preset. */
export function StudioCosts() {
  const costs = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/costs")), []));
  return (
    <section aria-labelledby="studio-costs-h">
      <h2 id="studio-costs-h">{translate("Biaya AI")}</h2>
      <Loaded resource={costs} what={translate("biaya")}>
        {(data) => {
          const limit = data.limits.daily_usd;
          const over = limit !== null && data.today_usd >= limit;
          const estimate = data.days.find((d) => d.day === new Date().toISOString().slice(0, 10))?.estimated_idr;
          const tokenLimit = data.limits.daily_tokens_million;
          return (
            <>
              <p role={over ? "alert" : undefined}>
                {translate("Hari ini (UTC):")} <strong>{dollars(data.today_usd)}</strong>
                {estimate && translate(" dilaporkan penyedia, perkiraan {amount} dari token", { amount: rupiah(estimate) })}
                {limit !== null
                  ? translate(" dari batas {limit}", { limit: dollars(limit) })
                  : translate(", tanpa batas harian")}
                .{over && translate(" Batas tercapai: task AI menunggu di antrean sampai batas dinaikkan atau hari berganti.")}
              </p>
              <p>
                {translate("Token hari ini:")} <strong>{millionTokens(data.today_tokens)}</strong>
                {tokenLimit !== null
                  ? translate(" dari batas {limit}", { limit: millionTokens(tokenLimit * 1_000_000) })
                  : translate(", tanpa batas harian")}
                .
              </p>
              {data.reached.length > 0 && (
                <div role="alert">
                  <p>{translate("Batas yang tercapai. Task AI di bawah ini menunggu sampai batasnya dinaikkan:")}</p>
                  <ul>
                    {data.reached.map((item) => (
                      <li key={`${item.scope}-${item.unit}`}>
                        {scopeName(item.scope)}: {amount(item.spent, item.unit)}
                        {translate(" dari batas {limit}", { limit: amount(item.limit, item.unit) })}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <p>
                <a href="#/pengaturan/ai">{translate("Ubah batas di Pengaturan")}</a>
              </p>
              <p className="muted">
                {data.limits.preset_daily_usd !== null &&
                  translate(" Per format: {amount} per hari.", { amount: dollars(data.limits.preset_daily_usd) })}
                {data.limits.video_usd !== null &&
                  translate(" Per Video: {amount}.", { amount: dollars(data.limits.video_usd) })}
                {data.limits.video_tokens_million !== null &&
                  translate(" Per Video: {amount}.", { amount: millionTokens(data.limits.video_tokens_million * 1_000_000) })}
              </p>
              <h3>{translate("Biaya AI per hari")}</h3>
              <DataTable
                short
                id="studio_cost_days"
                name={translate("Biaya AI per hari")}
                columns={[{ key: "day", label: translate("Hari") }, { key: "usd", label: translate("Biaya") }]}
                first={{ key: "day", order: "desc" }}
                empty={translate("Belum ada biaya tercatat.")}
                rows={data.days.map((d) => ({ key: d.day, cells: [d.day, spent(d)], values: [d.day, sortable(d)] }))}
              />
              {data.usual.length > 0 && (
                <>
                  <h3>{translate("Pemakaian yang biasa per task")}</h3>
                  <p className="muted">
                    {translate("Nilai tengah dari task yang selesai dalam 30 hari terakhir. Task yang tidak melaporkan token tidak dihitung.")}
                  </p>
                  <DataTable
                    short
                    id="studio_cost_usual"
                    name={translate("Pemakaian yang biasa per task")}
                    columns={[
                      { key: "kind", label: translate("Task") },
                      { key: "format", label: translate("Format") },
                      { key: "tokens", label: translate("Token") },
                      { key: "high", label: translate("90% di bawah") },
                      { key: "steps", label: translate("Langkah AI") },
                      { key: "seconds", label: translate("Lama") },
                      { key: "retried", label: translate("Diulang") },
                    ]}
                    first={{ key: "tokens", order: "desc" }}
                    empty=""
                    rows={data.usual.map((u) => {
                      const unknown = translate("Tidak diketahui");
                      const format = u.format ? translate(u.format === "long" ? "Long" : "Short") : "-";
                      return {
                        key: `${u.kind}-${u.format}`,
                        cells: [
                          kindLabel(u.kind),
                          format,
                          millionTokens(u.tokens),
                          millionTokens(u.tokens_high),
                          u.steps === null ? unknown : count(Math.round(u.steps)),
                          u.seconds === null ? unknown : elapsed(u.seconds),
                          translate("{n} dari {total}", { n: u.retried, total: u.samples }),
                        ],
                        values: [kindLabel(u.kind), format, ...[u.tokens, u.tokens_high, u.steps ?? 0, u.seconds ?? 0, u.retried].map(String)],
                      };
                    })}
                  />
                </>
              )}
              {data.presets.length > 0 && (
                <>
                  <h3>{translate("Biaya hari ini per format")}</h3>
                  <DataTable
                    short
                    id="studio_cost_presets"
                    name={translate("Biaya hari ini per format")}
                    columns={[{ key: "preset", label: translate("Format") }, { key: "usd", label: translate("Biaya") }]}
                    first={{ key: "usd", order: "desc" }}
                    empty=""
                    rows={data.presets.map((p) => {
                      const preset = p.preset_key || translate("tanpa format");
                      return { key: p.preset_key || "-", cells: [preset, spent(p)], values: [preset, sortable(p)] };
                    })}
                  />
                </>
              )}
            </>
          );
        }}
      </Loaded>
    </section>
  );
}
