import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { aspect, when } from "../format";
import { useResource } from "../hooks";
import { jobRef } from "../labels";
import { Badge, Loaded, Panel, ReasonAction } from "../parts";
import { TaskGraph } from "../TaskGraph";

export function Job({ id }: { id: string }) {
  const detail = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/instances/{instance_id}", {
            params: { path: { instance_id: id } },
          }),
        ),
      [id],
    ),
  );

  return (
    <Loaded resource={detail} what="job">
      {({ instance, version_number, tasks, can_cancel, server_time }) => (
        <>
          <Panel icon="clapper" title={instance.title} note={`ID: ${jobRef(instance)}`}>
            <dl className="facts">
              <dt>Status</dt>
              <dd>
                <Badge value={instance.state} />
              </dd>
              <dt>Workflow</dt>
              <dd>
                {instance.workflow_name}, versi {version_number}
              </dd>
              <dt>Paket</dt>
              <dd>
                {instance.package_id
                  ? `${instance.package_id} revisi ${instance.package_revision}`
                  : "Dimulai manual"}
              </dd>
              <dt>Rasio</dt>
              <dd>{aspect(instance.width, instance.height)}</dd>
              <dt>Dibuat</dt>
              <dd>{when(instance.created_at)}</dd>
              <dt>Audit</dt>
              <dd>
                <a href={`#/audit/workflow_instance/${instance.id}`}>Riwayat job ini</a>
              </dd>
            </dl>
            {can_cancel && (
              <ReasonAction
                label="Batalkan"
                subject="job ini"
                required={false}
                done={detail.reload}
                run={(reason) =>
                  unwrap(
                    api.POST("/v1/owner/instances/{instance_id}/cancel", {
                      params: { path: { instance_id: instance.id } },
                      body: { reason: reason || null },
                    }),
                  )
                }
              />
            )}
          </Panel>
          <Panel
            icon="graph"
            title="Task Graph"
            note="Tahap berjalan dari kiri ke kanan. Tiap task menyebut task yang ditunggunya."
          >
            <TaskGraph tasks={tasks} now={server_time} done={detail.reload} />
          </Panel>
        </>
      )}
    </Loaded>
  );
}
