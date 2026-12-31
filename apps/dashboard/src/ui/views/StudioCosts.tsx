import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { dollars } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { intlLocale } from "../preferences";
import { DataTable } from "../DataTable";
import { Loaded } from "../parts";

/** Fixed decimals, so amounts sort by size. */
const sortable = (usd: number) => usd.toFixed(6);

const millions = (tokens: number) =>
  translate("{n} juta token", { n: (tokens / 1_000_000).toLocaleString(intlLocale(), { maximumFractionDigits: 1 }) });
const amount = (value: number, unit: "usd" | "tokens") => (unit === "usd" ? dollars(value) : millions(value));

/** What a limit covers: the whole day, one preset, or one Video (with a link to it). */
function scopeName(scope: string) {
  const [what, name = ""] = scope.split(/:(.*)/);
  if (what === "video") return <a href={`#/studio/${encodeURIComponent(name)}`}>{name}</a>;
  return what === "preset" ? translate("Preset {name}, hari ini", { name }) : translate("Semua task AI hari ini (UTC)");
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
          const tokenLimit = data.limits.daily_tokens_million;
          return (
            <>
              <p role={over ? "alert" : undefined}>
                {translate("Hari ini (UTC):")} <strong>{dollars(data.today_usd)}</strong>
                {limit !== null
                  ? translate(" dari batas {limit}", { limit: dollars(limit) })
                  : translate(", tanpa batas harian")}
                .{over && translate(" Batas tercapai: task AI menunggu di antrean sampai batas dinaikkan atau hari berganti.")}
              </p>
              <p>
                {translate("Token hari ini:")} <strong>{millions(data.today_tokens)}</strong>
                {tokenLimit !== null
                  ? translate(" dari batas {limit}", { limit: millions(tokenLimit * 1_000_000) })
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
                <a href="#/pengaturan/lanjutan">{translate("Ubah batas di Pengaturan")}</a>
              </p>
              <p className="muted">
                {data.limits.preset_daily_usd !== null &&
                  translate(" Per preset: {amount} per hari.", { amount: dollars(data.limits.preset_daily_usd) })}
                {data.limits.video_usd !== null &&
                  translate(" Per Video: {amount}.", { amount: dollars(data.limits.video_usd) })}
                {data.limits.video_tokens_million !== null &&
                  translate(" Per Video: {amount}.", { amount: millions(data.limits.video_tokens_million * 1_000_000) })}
              </p>
              <h3>{translate("Biaya AI per hari")}</h3>
              <DataTable
                short
                id="studio_cost_days"
                name={translate("Biaya AI per hari")}
                columns={[{ key: "day", label: translate("Hari") }, { key: "usd", label: translate("Biaya") }]}
                first={{ key: "day", order: "desc" }}
                empty={translate("Belum ada biaya tercatat.")}
                rows={data.days.map((d) => ({ key: d.day, cells: [d.day, dollars(d.usd)], values: [d.day, sortable(d.usd)] }))}
              />
              {data.presets.length > 0 && (
                <>
                  <h3>{translate("Biaya hari ini per preset")}</h3>
                  <DataTable
                    short
                    id="studio_cost_presets"
                    name={translate("Biaya hari ini per preset")}
                    columns={[{ key: "preset", label: translate("Preset") }, { key: "usd", label: translate("Biaya") }]}
                    first={{ key: "usd", order: "desc" }}
                    empty=""
                    rows={data.presets.map((p) => {
                      const preset = p.preset_key || translate("tanpa preset");
                      return { key: p.preset_key || "-", cells: [preset, dollars(p.usd)], values: [preset, sortable(p.usd)] };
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
