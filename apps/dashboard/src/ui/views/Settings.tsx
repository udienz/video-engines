import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { size } from "../format";
import { useResource } from "../hooks";
import { Loaded, Panel, Table } from "../parts";

export function Settings() {
  const settings = useResource(useCallback(() => unwrap(api.GET("/v1/owner/settings")), []), false);
  return (
    <Loaded resource={settings} what="pengaturan">
      {(value) => (
        <>
          <Panel
            icon="gear"
            title="Pengaturan berlaku"
            note="Hanya dibaca. Perubahan dilakukan di konfigurasi server."
          >
            <dl className="facts">
              <dt>Workflow intake</dt>
              <dd>{value.intake_workflow_key ?? "Belum dikonfigurasi (intake menolak paket)"}</dd>
              <dt>Penyedia penyimpanan</dt>
              <dd>{value.storage_provider}</dd>
              <dt>Ukuran artifact maksimum</dt>
              <dd>{size(value.max_artifact_bytes)}</dd>
              <dt>Masa sesi login</dt>
              <dd>{Math.round(value.session_seconds / 3600)} jam</dd>
              <dt>Heartbeat worker</dt>
              <dd>setiap {value.heartbeat_interval_seconds} dtk</dd>
              <dt>Masa lease</dt>
              <dd>{value.lease_seconds} dtk</dd>
              <dt>Eksekusi maksimum per task</dt>
              <dd>{value.max_executions}</dd>
            </dl>
          </Panel>
          <Panel icon="clock" title="Batas waktu per kelas task">
            <Table
              caption="Batas waktu per kelas task"
              columns={["Kelas", "Batas"]}
              empty="Belum ada batas waktu."
              rows={Object.entries(value.timeouts_seconds).map(([name, seconds]) => ({
                key: name,
                cells: [<code>{name}</code>, `${seconds} dtk`],
              }))}
            />
          </Panel>
        </>
      )}
    </Loaded>
  );
}
