import { useCallback } from "react";
import { api, contentUrl, unwrap, type Schemas } from "../../api/client";
import { age, size, when } from "../format";
import { useResource } from "../hooks";
import { HOLD_ACTION, nodeLabel, reasonLabel } from "../labels";
import { translate } from "../i18n";
import { Badge, Code, Loaded, Panel, Table } from "../parts";
import { TaskActions } from "../TaskActions";
import { Progress } from "../TaskGraph";

function Linked({ title, items }: { title: string; items: Schemas["NamedArtifact"][] }) {
  return (
    <Panel icon="folder" title={title}>
      <Table
        caption={title}
        columns={[translate("Slot"), translate("Tipe"), translate("Ukuran"), translate("Berkas")]}
        empty={translate("Belum ada {what} tercatat.", { what: title.toLowerCase() })}
        rows={items.map(({ name, artifact }) => ({
          key: name,
          cells: [
            name,
            artifact.artifact_type,
            size(artifact.size_bytes),
            <a href={contentUrl(artifact.id)}>
              {translate("Buka")} <span className="visually-hidden">{name}</span>
            </a>,
          ],
        }))}
      />
    </Panel>
  );
}

export function Task({ id }: { id: string }) {
  const detail = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/tasks/{task_id}", { params: { path: { task_id: id } } })),
      [id],
    ),
  );

  return (
    <Loaded resource={detail} what={translate("task")}>
      {({ task, attempts, inputs, outputs, server_time }) => (
        <>
          <Panel icon="gear" title={`Task ${nodeLabel(task.node_id)}`} note={task.workflow_key}>
            <dl className="facts">
              <dt>{translate("Status")}</dt>
              <dd>
                <Badge value={task.state} />
              </dd>
              <dt>{translate("Tipe")}</dt>
              <dd>
                <Code>{task.task_type}</Code>
              </dd>
              <dt>{translate("Alasan")}</dt>
              <dd>
                {task.state_reason_code ? (
                  <>
                    {reasonLabel(task.state_reason_code)} <Code>{task.state_reason_code}</Code>
                  </>
                ) : (
                  translate("Tidak ada")
                )}
              </dd>
              <dt>{translate("Sejak")}</dt>
              <dd>{when(task.state_changed_at)}</dd>
              <dt>{translate("Job")}</dt>
              <dd>
                <a href={`#/jobs/${task.workflow_instance_id}`}>{translate("Kembali ke job")}</a>
              </dd>
              <dt>{translate("Audit")}</dt>
              <dd>
                <a href={`#/audit/task_instance/${task.id}`}>{translate("Riwayat task ini")}</a>
              </dd>
            </dl>
            {task.state === "HOLD" && <p>{HOLD_ACTION}</p>}
            <Progress task={task} now={server_time} />
            <TaskActions task={task} done={detail.reload} />
          </Panel>
          <Panel icon="list" title={translate("Percobaan")} note={translate("Terbaru di atas.")}>
            <Table
              caption="Percobaan"
              columns={[translate("Ke"), translate("Status"), translate("Worker"), translate("Mulai"), translate("Heartbeat"), translate("Selesai"), translate("Kegagalan")]}
              empty={translate("Belum pernah dikirim ke worker.")}
              rows={attempts.map((attempt) => ({
                key: attempt.attempt_number,
                cells: [
                  attempt.attempt_number,
                  <Badge value={attempt.state} />,
                  attempt.worker_name ? (
                    <>
                      <Code>{attempt.worker_name}</Code> {translate("di")} <Code>{attempt.node_name}</Code>
                    </>
                  ) : (
                    translate("Belum ditugaskan")
                  ),
                  when(attempt.started_at),
                  age(attempt.last_heartbeat_at, server_time),
                  when(attempt.finished_at),
                  attempt.failure_reason_code
                    ? `${attempt.failure_class}: ${attempt.failure_reason_code}`
                    : translate("Tidak ada"),
                ],
              }))}
            />
          </Panel>
          <Linked title={translate("Input")} items={inputs} />
          <Linked title={translate("Output")} items={outputs} />
        </>
      )}
    </Loaded>
  );
}
