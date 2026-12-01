import { useCallback, useState } from "react";
import { api, unwrap } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { describeEvent } from "../labels";
import { Loaded, Pager, Panel, Table } from "../parts";

export function Audit({ entityType, entityId }: { entityType?: string; entityId?: string }) {
  const [before, setBefore] = useState<number>();
  const list = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/audit", {
            params: { query: { entity_type: entityType, entity_id: entityId, before } },
          }),
        ),
      [entityType, entityId, before],
    ),
  );
  return (
    <Panel icon="list" title="Log audit" note="Terbaru di atas. Catatan tidak dapat diubah.">
      {entityId && (
        <p>
          Kejadian {entityType?.replaceAll("_", " ")} <code>{entityId}</code>.{" "}
          <a href="#/audit">Tampilkan semua</a>
        </p>
      )}
      <Loaded resource={list} what="log audit">
        {(page) => (
          <>
            <Table
              caption="Log audit"
              columns={["Waktu", "Kejadian", "Subjek", "Pelaku", "Alasan", "Perubahan"]}
              empty="Belum ada kejadian tercatat."
              rows={page.items.map((event) => ({
                key: event.id,
                cells: [
                  when(event.occurred_at),
                  <>
                    {describeEvent(event)?.text} <code>{event.action}</code>
                  </>,
                  <a href={`#/audit/${event.entity_type}/${encodeURIComponent(event.entity_id)}`}>
                    {event.entity_type} <code>{event.entity_id.slice(0, 12)}</code>
                  </a>,
                  `${event.actor_type} ${event.actor_id}`,
                  [event.reason_code, event.reason].filter(Boolean).join(": "),
                  event.before || event.after ? (
                    <details>
                      <summary>Rincian</summary>
                      <pre>
                        {JSON.stringify({ before: event.before, after: event.after }, null, 2)}
                      </pre>
                    </details>
                  ) : (
                    ""
                  ),
                ],
              }))}
            />
            <Pager cursor={before} next={page.next} onChange={setBefore} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
