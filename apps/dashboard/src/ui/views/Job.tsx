import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { aspect, when } from "../format";
import { useResource } from "../hooks";
import { translate } from "../i18n";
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
    <Loaded resource={detail} what={translate("job")}>
      {({ instance, version_number, tasks, can_cancel, server_time }) => (
        <>
          <Panel icon="clapper" title={instance.title} note={`ID: ${jobRef(instance)}`}>
            <dl className="facts">
              <dt>{translate("Status")}</dt>
              <dd>
                <Badge value={instance.state} />
              </dd>
              <dt>{translate("Workflow")}</dt>
              <dd>
                {translate("{name}, versi {version}", {
                  name: instance.workflow_name,
                  version: version_number,
                })}
              </dd>
              <dt>{translate("Paket")}</dt>
              <dd>
                {instance.package_id
                  ? translate("{package} revisi {revision}", {
                      package: instance.package_id,
                      revision: instance.package_revision ?? "",
                    })
                  : translate("Dimulai manual")}
              </dd>
              <dt>{translate("Rasio")}</dt>
              <dd>{aspect(instance.width, instance.height)}</dd>
              <dt>{translate("Dibuat")}</dt>
              <dd>{when(instance.created_at)}</dd>
              <dt>{translate("Audit")}</dt>
              <dd>
                <a className="inline-action" href={`#/audit/workflow_instance/${instance.id}`}>
                  {translate("Riwayat job ini")}
                </a>
              </dd>
            </dl>
            {can_cancel && (
              <ReasonAction
                label={translate("Batalkan")}
                subject={translate("job ini")}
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
            title={translate("Task Graph")}
            note={translate(
              "Tahap berjalan dari kiri ke kanan. Tiap task menyebut task yang ditunggunya.",
            )}
          >
            <TaskGraph tasks={tasks} now={server_time} done={detail.reload} />
          </Panel>
        </>
      )}
    </Loaded>
  );
}
