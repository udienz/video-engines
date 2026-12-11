import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { dollars } from "../format";
import { useResource } from "../hooks";
import { Loaded, Table } from "../parts";

/** Today's AI spend against the limits, the last days, and today's spend per preset. */
export function StudioCosts() {
  const costs = useResource(useCallback(() => unwrap(api.GET("/v1/owner/studio/costs")), []));
  return (
    <section aria-labelledby="studio-costs-h" className="costs">
      <h3 id="studio-costs-h">Biaya AI</h3>
      <Loaded resource={costs} what="biaya">
        {(data) => {
          const limit = data.limits.daily_usd;
          const over = limit !== null && data.today_usd >= limit;
          return (
            <>
              <p role={over ? "alert" : undefined}>
                Hari ini (UTC): <strong>{dollars(data.today_usd)}</strong>
                {limit !== null ? ` dari batas ${dollars(limit)}` : ", tanpa batas harian"}.
                {over && " Batas tercapai: task AI menunggu di antrean sampai batas dinaikkan atau hari berganti."}
              </p>
              <p className="muted">
                Batas diatur di Pengaturan, kelompok Studio.
                {data.limits.preset_daily_usd !== null && ` Per preset: ${dollars(data.limits.preset_daily_usd)} per hari.`}
                {data.limits.video_usd !== null && ` Per Video: ${dollars(data.limits.video_usd)}.`}
              </p>
              <Table
                caption="Biaya AI per hari"
                columns={["Hari", "Biaya"]}
                empty="Belum ada biaya tercatat."
                rows={data.days.map((d) => ({ key: d.day, cells: [d.day, dollars(d.usd)] }))}
              />
              {data.presets.length > 0 && (
                <Table
                  caption="Biaya hari ini per preset"
                  columns={["Preset", "Biaya"]}
                  empty=""
                  rows={data.presets.map((p) => ({
                    key: p.preset_key || "-",
                    cells: [p.preset_key || "tanpa preset", dollars(p.usd)],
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
