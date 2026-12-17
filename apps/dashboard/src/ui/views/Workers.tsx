import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { age } from "../format";
import { useResource } from "../hooks";
import { capabilityLabel, stateLabel } from "../labels";
import { Badge, Code, Loaded, Panel, Table } from "../parts";
import { WorkerList } from "../panels/WorkerList";

export function Workers() {
  const list = useResource(useCallback(() => unwrap(api.GET("/v1/owner/workers")), []));
  return (
    <Loaded resource={list} what="worker">
      {({ items, server_time }) => {
        // Retired workers stay out of the inventory; the server already leaves them out and
        // this guard keeps an older API from showing them again.
        const active = items.filter((worker) => worker.state !== "DISABLED");
        return (
          <>
            <Panel icon="server" title="Status" note="Heartbeat dan pemakaian sumber daya.">
              <WorkerList workers={active} now={server_time} />
            </Panel>
            <Panel icon="list" title="Rincian" note="Kapasitas dan kapabilitas per worker.">
              <Table
                caption="Rincian worker"
                columns={["Worker", "Node", "Status", "Dipakai", "Telemetri", "Kapabilitas"]}
                empty="Belum ada worker."
                rows={active.map((worker) => ({
                  key: worker.id,
                  cells: [
                    worker.name,
                    worker.node_name,
                    <Badge value={worker.state} />,
                    `${worker.active_attempts} dari ${worker.max_concurrency}`,
                    age(worker.telemetry_at, server_time),
                    <ul className="plain-list">
                      {worker.capabilities.map((c) => (
                        <li key={c.capability}>
                          {capabilityLabel(c.capability)} <Code>{c.capability}</Code>{" "}
                          {c.status === "validated" ? "tervalidasi" : stateLabel(c.status)}
                        </li>
                      ))}
                    </ul>,
                  ],
                }))}
              />
            </Panel>
          </>
        );
      }}
    </Loaded>
  );
}
