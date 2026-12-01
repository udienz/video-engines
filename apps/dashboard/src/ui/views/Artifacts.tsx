import { useCallback, useState } from "react";
import { api, contentUrl, unwrap } from "../../api/client";
import { short, size, when } from "../format";
import { useResource } from "../hooks";
import { Badge, Loaded, Pager, Panel, Table } from "../parts";

export function Artifacts() {
  const [before, setBefore] = useState<string>();
  const list = useResource(
    useCallback(
      () => unwrap(api.GET("/v1/owner/artifacts", { params: { query: { before } } })),
      [before],
    ),
  );
  return (
    <Panel icon="folder" title="Semua artifact" note="Terbaru di atas.">
      <Loaded resource={list} what="artifact">
        {(page) => (
          <>
            <Table
              caption="Artifact"
              columns={["Artifact", "Tipe", "Status", "Ukuran", "Asal", "Dibuat"]}
              empty="Belum ada artifact. Aset unggahan dan output task muncul di sini."
              rows={page.items.map((artifact) => ({
                key: artifact.id,
                cells: [
                  artifact.state === "PROMOTED" ? (
                    <a href={contentUrl(artifact.id)}>
                      <code>{short(artifact.id)}</code>
                    </a>
                  ) : (
                    <code>{short(artifact.id)}</code>
                  ),
                  artifact.artifact_type,
                  <Badge value={artifact.state} />,
                  size(artifact.size_bytes),
                  artifact.produced_by_task_id ? (
                    <a href={`#/tasks/${artifact.produced_by_task_id}`}>Output task</a>
                  ) : (
                    "Unggahan"
                  ),
                  when(artifact.created_at),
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
