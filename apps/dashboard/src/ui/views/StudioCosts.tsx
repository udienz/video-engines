import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { dollars } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Loaded, Table } from "../parts";

/** Today's AI spend against the limits, the last days, and today's spend per preset. */
export function StudioCosts() {
  const costs = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/costs")), []));
  return (
    <section aria-labelledby="studio-costs-h" className="costs">
      <h3 id="studio-costs-h">{translate("Biaya AI")}</h3>
      <Loaded resource={costs} what={translate("biaya")}>
        {(data) => {
          const limit = data.limits.daily_usd;
          const over = limit !== null && data.today_usd >= limit;
          return (
            <>
              <p role={over ? "alert" : undefined}>
                {translate("Hari ini (UTC):")} <strong>{dollars(data.today_usd)}</strong>
                {limit !== null
                  ? translate(" dari batas {limit}", { limit: dollars(limit) })
                  : translate(", tanpa batas harian")}
                .{over && translate(" Batas tercapai: task AI menunggu di antrean sampai batas dinaikkan atau hari berganti.")}
              </p>
              <p className="muted">
                {translate("Batas diatur di Pengaturan, kelompok Studio.")}
                {data.limits.preset_daily_usd !== null &&
                  translate(" Per preset: {amount} per hari.", { amount: dollars(data.limits.preset_daily_usd) })}
                {data.limits.video_usd !== null &&
                  translate(" Per Video: {amount}.", { amount: dollars(data.limits.video_usd) })}
              </p>
              <Table
                caption={translate("Biaya AI per hari")}
                columns={[translate("Hari"), translate("Biaya")]}
                empty={translate("Belum ada biaya tercatat.")}
                rows={data.days.map((d) => ({ key: d.day, cells: [d.day, dollars(d.usd)] }))}
              />
              {data.presets.length > 0 && (
                <Table
                  caption={translate("Biaya hari ini per preset")}
                  columns={[translate("Preset"), translate("Biaya")]}
                  empty=""
                  rows={data.presets.map((p) => ({
                    key: p.preset_key || "-",
                    cells: [p.preset_key || translate("tanpa preset"), dollars(p.usd)],
                  }))}
                />
              )}
            </>
          );
        }}
      </Loaded>
    </section>
  );
}
