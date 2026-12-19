import { useCallback } from "react";
import { api, contentUrl, unwrap } from "../../api/client";
import { short, size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { translate } from "../i18n";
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
    <Panel icon="folder" title={translate("Semua artifact")} note={translate("Terbaru di atas.")}>
      <Loaded resource={list} what={translate("artifact")}>
        {(page) => (
          <>
            <Table
              caption={translate("Artifact")}
              columns={[
                translate("Artifact"),
                translate("Tipe"),
                translate("Status"),
                translate("Ukuran"),
                translate("Asal"),
                translate("Dibuat"),
              ]}
              empty={translate(
                "Belum ada artifact. Aset unggahan dan output task muncul di sini.",
              )}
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
                    <a href={`#/tasks/${artifact.produced_by_task_id}`}>{translate("Output task")}</a>
                  ) : (
                    translate("Unggahan")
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
