import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { short, timeOfDay } from "../format";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { describeEvent } from "../labels";
import { Loaded, Panel } from "../parts";

export function AuditFeed() {
  const events = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/audit", { params: { query: { limit: 20 } } })),
      [],
    ),
  );
  return (
    <Panel
      icon="doc"
      title="Aktivitas Audit Terbaru"
      note="Jejak aktivitas penting pada sistem."
      link={{ href: "#/audit", label: "Lihat semua log" }}
    >
      <Loaded resource={events} what="log audit">
        {(page) => {
          const shown = page.items
            .flatMap((event) => {
              const said = describeEvent(event);
              return said ? [{ event, ...said }] : [];
            })
            .slice(0, 5);
          if (shown.length === 0) {
            // Say why it is empty and where the whole story is, instead of a line the owner cannot
            // tell apart from a broken page.
            return (
              <p className="empty">
                Tidak ada kejadian produksi dalam {page.items.length} kejadian terakhir.{" "}
                <a href="#/audit">Buka Audit Log</a>.
              </p>
            );
          }
          return (
            <ul className="feed">
              {shown.map(({ event, text, icon, tone }) => (
                <li key={event.id}>
                  <Icon name="clock" size={15} />
                  <time dateTime={event.occurred_at}>{timeOfDay(event.occurred_at)}</time>
                  <span className={tone}>
                    <Icon name={icon} size={18} />
                  </span>
                  <span>
                    <a href={`#/audit/${event.entity_type}/${encodeURIComponent(event.entity_id)}`}>
                      {text}
                    </a>
                    {event.workflow_instance_id &&
                      ` (${event.package_id ?? `JOB-${short(event.workflow_instance_id)}`})`}
                  </span>
                </li>
              ))}
            </ul>
          );
        }}
      </Loaded>
    </Panel>
  );
}
