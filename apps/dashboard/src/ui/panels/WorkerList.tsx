import type { Schemas } from "../../api/client";
import { age } from "../format";
import { translate } from "../i18n";
import { capabilitySummary, stateLabel } from "../labels";

type Worker = Schemas["Worker"];

/** Memory is reported in MiB and shown in the binary gigabytes it is sold in. */
const gigabytes = (mib: number) =>
  (mib / 1024).toLocaleString("id-ID", { maximumFractionDigits: 1 });

function used(total: number | null, free: number | null): number | null {
  if (!total || free === null) return null;
  return Math.round(((total - free) / total) * 100);
}

/** Status, heartbeat, and load per worker. Old or missing telemetry shows as a dash. */
export function WorkerList({ workers, now }: { workers: Worker[]; now: string }) {
  if (workers.length === 0) {
    return (
      <p className="empty">
        {translate("Belum ada worker. Daftarkan worker di host Worker Gateway.")}
      </p>
    );
  }
  return (
    <ul className="workers">
      {workers.map((worker) => {
        const cpu = used(worker.cpu_cores_total, worker.cpu_cores_free);
        const memory = used(worker.memory_mb_total, worker.memory_mb_free);
        const status = worker.online
          ? stateLabel(worker.state === "DRAINING" ? "DRAINING" : "ONLINE")
          : stateLabel(worker.state === "DISABLED" ? "DISABLED" : "OFFLINE");
        return (
          <li key={worker.id} className={worker.online ? "online" : "offline"}>
            <div className="worker-name">
              <span className="dot" aria-hidden="true" />
              <div>
                <strong>{worker.name}</strong>
                <small>
                  {worker.online ? (
                    <>
                      <span className="visually-hidden">{status}. </span>
                      {capabilitySummary(worker.capabilities)}
                    </>
                  ) : (
                    status
                  )}
                </small>
              </div>
            </div>
            <div>
              <small>{translate("Heartbeat")}</small>
              <span>{age(worker.last_heartbeat_at, now)}</span>
            </div>
            <div>
              <small>CPU</small>
              {cpu === null ? (
                <span>–</span>
              ) : (
                <span className="load">
                  <meter min={0} max={100} high={60} optimum={0} value={cpu} aria-label="CPU" />
                  {cpu}%
                </span>
              )}
            </div>
            <div>
              <small>{translate("Memori")}</small>
              <span>
                {memory === null
                  ? "–"
                  : `${gigabytes(worker.memory_mb_total! - worker.memory_mb_free!)} / ${gigabytes(
                      worker.memory_mb_total!,
                    )} GB (${memory}%)`}
              </span>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
