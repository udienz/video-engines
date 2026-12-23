import { useCallback } from "react";
import { api, contentUrl, unwrap } from "../../api/client";
import { short, size, when } from "../format";
import { useHashQuery, useResource } from "../hooks";
import { ViewOptions } from "../tableView";
import { useView, useWhenReady } from "../useView";
import { translate } from "../i18n";
import { Badge, Code, Loaded, Pager, Panel, Table } from "../parts";

export function Artifacts() {
  const [query, setQuery] = useHashQuery();
  const before = query.get("before") ?? undefined;
  const view = useView("artifacts", { pageSize: 25, sorts: ["type", "status", "size", "origin", "created"] });
  const { pageSize, sort, order } = view;
  const load = useCallback(
    () => unwrap(api.GET("/v1/owner/artifacts", { params: { query: { before, limit: pageSize, sort: sort as "type", order } } })),
    [before, pageSize, sort, order],
  );
  const list = useResource(useWhenReady(view.ready, load));
  const columns: [string, string][] = [
    ["type", translate("Tipe")],
    ["status", translate("Status")],
    ["size", translate("Ukuran")],
    ["origin", translate("Asal")],
    ["created", translate("Dibuat")],
  ];
  return (
    <Panel icon="folder" title={translate("Semua artifact")} note={sort ? undefined : translate("Terbaru di atas.")}>
      <ViewOptions view={view} columns={columns} />
      <Loaded resource={list} what={translate("artifact")}>
        {(page) => (
          <>
            <Table
              caption={translate("Artifact")}
              columns={[translate("Artifact"), ...columns.map(([, label]) => label)]}
              paged={false}
              view={view}
              sorts={[undefined, ...columns.map(([key]) => key)]}
              hidden={columns.flatMap(([key], index) => (view.hidden.has(key) ? [index + 1] : []))}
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
