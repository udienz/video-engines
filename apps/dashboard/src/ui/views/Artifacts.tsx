import { useCallback } from "react";
import { api, contentUrl, unwrap } from "../../api/client";
import { short, size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { Badge, Code, Loaded, Pager, Panel, Table } from "../parts";

export function Artifacts() {
  const [query, setQuery] = useHashQuery();
  const before = query.get("before") ?? undefined;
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
                      <Code>{short(artifact.id)}</Code>
                    </a>
                  ) : (
                    <Code>{short(artifact.id)}</Code>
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
            <Pager cursor={before} next={page.next} onChange={(cursor) => setQuery({ before: cursor })} />
          </>
        )}
      </Loaded>
    </Panel>
  );
}
