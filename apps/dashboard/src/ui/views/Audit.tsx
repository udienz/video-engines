import { useCallback, type ReactNode } from "react";
import { api, unwrap } from "../../api/client";
import { Button } from "../../components/ui/button";
import { when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
import { describeEvent } from "../labels";
import { Code, Loaded, Pager, Panel, Table } from "../parts";

type Event = NonNullable<Awaited<ReturnType<typeof load>>>["items"][number];

function load(entityType?: string, entityId?: string, before?: number) {
  return unwrap(
    api.GET("/v1/owner/audit", {
      params: { query: { entity_type: entityType, entity_id: entityId, before } },
    }),
  );
}

const filterHref = (type: string, id: string) => `#/audit/${type}/${encodeURIComponent(id)}`;

/** Names the server can resolve; the raw identifiers stay in the detail for the record. */
function actor(event: Event): string {
  if (event.actor_name) return event.actor_name;
  if (event.actor_type === "owner") return translate("Pemilik");
  if (event.actor_type === "system") return translate("Sistem");
  if (event.actor_type === "worker") return translate("Worker");
  return event.actor_type;
}

function subject(event: Event): ReactNode {
  const label = event.subject_label ?? event.entity_type.replaceAll("_", " ");
  return (
    <>
      {event.subject_href ? <a href={event.subject_href}>{label}</a> : label}{" "}
      <a className="text-xs" href={filterHref(event.entity_type, event.entity_id)}>
        {translate("Riwayat subjek ini")}
      </a>
    </>
  );
}

const fieldName = (key: string) => key.replaceAll("_", " ");

/** Before and after as label and value pairs, not a JSON blob. */
function Changes({ event }: { event: Event }) {
  const before = event.before ?? {};
  const after = event.after ?? {};
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort();
  if (keys.length === 0) return <p>{translate("Tidak ada perubahan yang dicatat.")}</p>;
  return (
    <dl className="audit-changes">
      {keys.map((key) => (
        <div key={key}>
          <dt>{fieldName(key)}</dt>
          <dd>
            {value(before[key])} → {value(after[key])}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Events the owner must see one by one, even when they repeat. */
const IMPORTANT = /fail|error|reject|deny|unauthor|invalid|hold|quarantine|cancel|approv|revoke|override|expired|timeout/i;

const stableEvent = (event: Event) =>
  !event.reason_code && !event.reason && !IMPORTANT.test(event.action);

const sameEvent = (left: Event, right: Event) =>
  left.action === right.action &&
  left.entity_type === right.entity_type &&
  left.entity_id === right.entity_id &&
  left.actor_type === right.actor_type &&
  left.actor_id === right.actor_id;

/** Repeated automatic events collapse for reading; the records themselves stay as they are. */
function runs(events: Event[]): { head: Event; all: Event[] }[] {
  const out: { head: Event; all: Event[] }[] = [];
  for (const event of events) {
    const previous = out[out.length - 1];
    if (previous && stableEvent(event) && stableEvent(previous.head) && sameEvent(previous.head, event)) {
      previous.all.push(event);
    } else {
      out.push({ head: event, all: [event] });
    }
  }
  return out;
}

function value(input: unknown): string {
  if (input === undefined || input === null) return "–";
  if (typeof input === "object") return JSON.stringify(input);
  return String(input);
}

export function Audit({ entityType, entityId }: { entityType?: string; entityId?: string }) {
  const [query, setQuery] = useHashQuery();
  const cursor = Number(query.get("before"));
  const before = query.get("before") && Number.isFinite(cursor) ? cursor : undefined;
  const list = useResource(
    useCallback(() => load(entityType, entityId, before), [entityType, entityId, before]),
  );
  const exportQuery = new URLSearchParams();
  if (entityType) exportQuery.set("entity_type", entityType);
  if (entityId) exportQuery.set("entity_id", entityId);
  const exportHref = `/api/v1/owner/audit/export?${exportQuery.toString()}`;
  return (
    <Panel icon="list" title={translate("Log audit")} note={translate("Terbaru di atas. Catatan tidak dapat diubah.")}>
      {entityId && (
        <p>
          {translate("Kejadian {kind}", { kind: entityType?.replaceAll("_", " ") ?? "" })}{" "}
          <Code>{entityId}</Code>. <a href="#/audit">{translate("Tampilkan semua")}</a>
        </p>
      )}
      <p className="actions">
        <Button asChild variant="outline">
          <a href={exportHref} download>
            {translate("Unduh CSV (filter ini)")}
          </a>
        </Button>
      </p>
      <Loaded resource={list} what={translate("log audit")}>
        {(page) => (
          <>
            <Table
              paged={false}
              caption={translate("Daftar kejadian")}
              columns={[
                translate("Waktu"),
                translate("Kejadian"),
                translate("Subjek"),
                translate("Pelaku"),
                translate("Alasan"),
                translate("Perubahan"),
              ]}
              empty={translate("Belum ada kejadian tercatat.")}
              rows={runs(page.items).map(({ head: event, all }) => ({
                key: event.id,
                cells: [
                  when(event.occurred_at),
                  <>
                    {describeEvent(event)?.text} <Code>{event.action}</Code>
                    {all.length > 1 && (
                      <small className="block muted">
                        {translate("berulang {count} kali sejak {since}", {
                          count: all.length,
                          since: when(all[all.length - 1].occurred_at),
                        })}
                      </small>
                    )}
                  </>,
                  subject(event),
                  actor(event),
                  [event.reason_code, event.reason].filter(Boolean).join(": ") || "–",
                  <details>
                    <summary>{translate("Rincian")}</summary>
                    <dl className="audit-detail">
                      <div>
                        <dt>{translate("Subjek")}</dt>
                        <dd>
                          {event.entity_type} <Code>{event.entity_id}</Code>
                        </dd>
                      </div>
                      <div>
                        <dt>{translate("Pelaku")}</dt>
                        <dd>
                          {event.actor_type} <Code>{event.actor_id}</Code>
                        </dd>
                      </div>
                    </dl>
                    <Changes event={event} />
                    {(event.before || event.after) && (
                      <details>
                        <summary>{translate("Data mentah (JSON)")}</summary>
                        <pre>{JSON.stringify({ before: event.before, after: event.after }, null, 2)}</pre>
                      </details>
                    )}
                    {all.length > 1 && (
                      <details>
                        <summary>
                          {translate("Semua {count} catatan", { count: all.length })}
                        </summary>
                        <ul>
                          {all.map((one) => (
                            <li key={one.id}>
                              {when(one.occurred_at)} <Code>{one.id}</Code>
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </details>,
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
