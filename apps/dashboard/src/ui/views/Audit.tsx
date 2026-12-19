import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { describeEvent } from "../labels";
import { Code, Loaded, Pager, Panel, Table } from "../parts";

export function Audit({ entityType, entityId }: { entityType?: string; entityId?: string }) {
  const [query, setQuery] = useHashQuery();
  const cursor = Number(query.get("before"));
  const before = query.get("before") && Number.isFinite(cursor) ? cursor : undefined;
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
    <Panel icon="list" title={translate("Log audit")} note={translate("Terbaru di atas. Catatan tidak dapat diubah.")}>
      {entityId && (
        <p>
          {translate("Kejadian {kind}", { kind: entityType?.replaceAll("_", " ") ?? "" })}{" "}
          <Code>{entityId}</Code>. <a href="#/audit">{translate("Tampilkan semua")}</a>
        </p>
      )}
      <Loaded resource={list} what={translate("log audit")}>
        {(page) => (
          <>
            <Table
              caption={translate("Log audit")}
              columns={[
                translate("Waktu"),
                translate("Kejadian"),
                translate("Subjek"),
                translate("Pelaku"),
                translate("Alasan"),
                translate("Perubahan"),
              ]}
              empty={translate("Belum ada kejadian tercatat.")}
              rows={page.items.map((event) => ({
                key: event.id,
                cells: [
                  when(event.occurred_at),
                  <>
                    {describeEvent(event)?.text} <Code>{event.action}</Code>
                  </>,
                  <a href={`#/audit/${event.entity_type}/${encodeURIComponent(event.entity_id)}`}>
                    {event.entity_type} <Code>{event.entity_id.slice(0, 12)}</Code>
                  </a>,
                  <span className="block max-w-64 break-words">
                    {event.actor_type} {event.actor_id}
                  </span>,
                  [event.reason_code, event.reason].filter(Boolean).join(": ") || "–",
                  event.before || event.after ? (
                    <details>
                      <summary>{translate("Rincian")}</summary>
                      <pre>
                        {JSON.stringify({ before: event.before, after: event.after }, null, 2)}
                      </pre>
                    </details>
                  ) : (
                    "–"
                  ),
                ],
              }))}
            />
            <Pager cursor={before} next={page.next} onChange={(next) => setQuery({ before: next === undefined ? undefined : String(next) })}
            />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
